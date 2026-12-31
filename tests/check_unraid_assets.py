"""Validate native Unraid plugin packaging; --public also checks GitHub downloads."""

import argparse
import re
from pathlib import Path
import struct
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zlib

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/"
ICON_URL = BASE + "icon.png"
PLG_URL = BASE + "gpu-tuner.plg"
MAX_BYTES = 2 * 1024 * 1024
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+-unraid\.[0-9]+(-beta\.[0-9]+)?$")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_png(data):
    require(data[:8] == b"\x89PNG\r\n\x1a\n", "Icon must contain PNG bytes, not SVG or an HTML error page")
    offset = 8
    kinds = []
    while offset < len(data):
        require(offset + 12 <= len(data), "Truncated PNG chunk")
        size = struct.unpack_from(">I", data, offset)[0]
        end = offset + 12 + size
        require(end <= len(data), "Truncated PNG data")
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + size]
        crc = struct.unpack_from(">I", data, offset + 8 + size)[0]
        require(zlib.crc32(kind + payload) & 0xffffffff == crc, "Invalid PNG checksum")
        if not kinds:
            require(kind == b"IHDR" and size == 13, "Missing PNG header")
            require(struct.unpack(">II", payload[:8]) == (256, 256), "Icon must be 256 x 256")
        kinds.append(kind)
        offset = end
        if kind == b"IEND":
            require(size == 0 and offset == len(data), "Invalid PNG end")
            break
    require(kinds and kinds[-1] == b"IEND" and b"IDAT" in kinds, "Incomplete PNG")


def parse_plg(data):
    text = data.decode("utf-8")
    require("<!DOCTYPE PLUGIN" in text, "PLG must declare its entity block")
    entities = {}
    for match in re.finditer(r'<!ENTITY\s+([A-Za-z_][\w.-]*)\s+"([^"]*)"\s*>', text):
        entities[match.group(1)] = match.group(2)

    def resolve(value):
        for _ in range(10):
            updated = value
            for key, replacement in entities.items():
                updated = updated.replace(f"&{key};", replacement)
            if updated == value:
                return value
            value = updated
        return value

    entities = {key: resolve(value) for key, value in entities.items()}
    cleaned = re.sub(r"<!DOCTYPE\s+PLUGIN\s*\[.*?\]>\s*", "", text, count=1, flags=re.S)
    cleaned = re.sub(
        r"&([A-Za-z_][\w.-]*);",
        lambda match: entities.get(match.group(1), match.group(0)),
        cleaned,
    )
    return ET.fromstring(cleaned)


def check_plg(data):
    root = parse_plg(data)
    require(root.tag == "PLUGIN", "Root element must be PLUGIN")
    require(root.get("name") == "gpu-tuner", "Plugin name must be gpu-tuner")
    require(root.get("author") == "0sy", "Plugin author must be 0sy")
    version = root.get("version", "")
    require(VERSION_RE.match(version), f"Invalid plugin version: {version!r}")
    require(
        root.get("pluginURL") == PLG_URL,
        f"pluginURL must be {PLG_URL}",
    )
    require(root.get("launch") == "Settings/GPUTuner", "launch must point at Settings/GPUTuner")
    require(root.get("icon") == "gpu-tuner.png", "icon must be the installed gpu-tuner.png")
    require((root.get("support") or "").startswith("https://"), "support URL required")
    require(bool(root.get("category")), "category required")

    files = root.findall("FILE")
    archive_name = f"/boot/config/plugins/gpu-tuner/source-{version}.tar.gz"
    archives = [entry for entry in files if entry.get("Name") == archive_name]
    require(len(archives) == 1, f"PLG must cache the archive at {archive_name}")
    archive = archives[0]
    require(
        (archive.findtext("URL") or "").strip()
        == f"https://github.com/0sy/gpu-tuner-unraid-plugin/archive/refs/tags/{version}.tar.gz",
        "PLG archive must use a URL child pointing at the immutable release tag tarball",
    )
    require(archive.get("URL") is None, "Unraid ignores a URL attribute on FILE; use <URL> child")
    require(archive.get("Run") is None, "Archive download FILE must not execute")

    inline_scripts = {}
    for entry in files:
        if entry.get("Name") is None and entry.get("Run") == "/bin/bash":
            method = entry.get("Method", "install")
            inline = "".join(entry.itertext())
            inline_scripts.setdefault(method, []).append(inline)
    install_scripts = inline_scripts.get("install", [])
    require(len(install_scripts) == 1, "PLG needs one inline install script")
    install = install_scripts[0]
    for required in (
        "tar -xzf",
        "--no-same-owner",
        "--no-same-permissions",
        "refusing source archive",
        "missing or unsafe source archive",
        "plugin/scripts/install.sh",
        version,
        "mktemp -d",
    ):
        require(required in install, f"Install script missing {required!r}")

    remove_scripts = []
    for entry in files:
        methods = (entry.get("Method") or "").split()
        if "remove" in methods and entry.get("Run") == "/bin/bash":
            remove_scripts.append("".join(entry.itertext()))
    require(len(remove_scripts) == 1, "PLG needs one inline remove script")
    remove = remove_scripts[0]
    for required in (
        "/usr/local/lib/gpu-tuner/remove.sh",
        "rm -rf /usr/local/lib/gpu-tuner /usr/local/emhttp/plugins/gpu-tuner",
        "rc.local_shutdown",
        "source-*.tar.gz",
        "Persistent settings and saved GPU state remain",
    ):
        require(required in remove, f"Remove script missing {required!r}")
    return version


def parse_page_header(text):
    header, separator, body = text.partition("\n---\n")
    require(separator == "\n---\n", "Plugin page must contain a header separator")
    values = {}
    for line in header.splitlines():
        match = re.fullmatch(r'([A-Za-z]+)="(.*)"', line.strip())
        if match:
            values[match.group(1)] = match.group(2)
    return values, body


def check_page_and_scripts():
    install_script = (ROOT / "plugin/scripts/install.sh").read_text()
    for required in (
        "check_container_conflict",
        "ghcr.io/0sy/gpu-tuner-unraid",
        "Back up the container appdata, stop and remove the container",
        'install -m 0644 "$SRC/icon.png" "$EMHTTP/icon.png"',
        'install -m 0644 "$SRC/icon.png" "$EMHTTP/gpu-tuner.png"',
        'SHUTDOWN="${ROOT}/etc/rc.d/rc.local_shutdown"',
        "#!/bin/bash",
        "rc.gpu-tuner stop",
        '"$SRC/plugin/emhttp/plugins/gpu-tuner/." "$EMHTTP/"',
        '"$SRC/plugin/rc.d/rc.gpu-tuner" "$RC"',
        '"$SRC/plugin/sbin/gpu-tuner-reset-password" "$RESET_HELPER"',
        '"$SRC/examples" "$LIB/examples"',
    ):
        require(required in install_script, f"install.sh missing {required!r}")
    rc_script = (ROOT / "plugin/rc.d/rc.gpu-tuner").read_text()
    require(
        '--data "$DATA" supervise --config "$CFG"' in rc_script,
        "rc.gpu-tuner must pass supervise options after the subcommand",
    )
    require(
        '--config "$CFG" supervise' not in rc_script,
        "rc.gpu-tuner passes --config before the supervise subcommand",
    )
    remove_script = (ROOT / "plugin/scripts/remove.sh").read_text()
    for required in (
        'rm -rf "$LIB" "$EMHTTP"',
        "source-*.tar.gz",
        "Persistent settings and saved GPU state remain",
        "rc.local_shutdown",
        "/run/gpu-tuner",
        "Retained files include the WebUI password hash",
    ):
        require(required in remove_script, f"remove.sh missing {required!r}")

    reset_helper = (ROOT / "plugin/sbin/gpu-tuner-reset-password").read_text()
    require("must be run as root" in reset_helper, "reset helper must require root")

    rc_script = (ROOT / "plugin/rc.d/rc.gpu-tuner").read_text()
    for required in ("/proc/$pid/cmdline", "/proc/$pid/task/$pid/children", "LOGFILE}.1"):
        require(required in rc_script, f"rc.gpu-tuner missing {required!r}")

    install_script = (ROOT / "plugin/scripts/install.sh").read_text()
    for required in ('SERVICE_USER="gpu-tuner"', "useradd", "groupadd"):
        require(required in install_script, f"install.sh missing {required!r}")

    default_cfg = (ROOT / "plugin/emhttp/plugins/gpu-tuner/default.cfg").read_text()
    for required in ('PORT="8765"', 'PUBLIC_URL=""', 'LAN_IP=""', 'BIND_IP=""'):
        require(required in default_cfg, f"default.cfg missing {required!r}")

    page_text = (ROOT / "plugin/emhttp/plugins/gpu-tuner/GPUTuner.page").read_text()
    header, body = parse_page_header(page_text)
    require(header.get("Menu") == "Settings:60", "Page must be in Settings at rank 60")
    require(header.get("Title") == "GPU Tuner", "Page title must be GPU Tuner")
    require(header.get("Icon") == "gpu-tuner.png", "Page icon must be gpu-tuner.png")
    require(header.get("Markdown") == "false", "Page must render raw HTML")

    for required in (
        'action="/update.php"',
        'name="#file" value="gpu-tuner/gpu-tuner.cfg"',
        'name="#include" value="/plugins/gpu-tuner/include/update.php"',
        'name="#command" value="/plugins/gpu-tuner/scripts/apply"',
        'name="PORT"',
        'name="PUBLIC_URL"',
        'name="LAN_IP"',
        'name="BIND_IP"',
        'name="#default"',
        "/plugins/gpu-tuner/include/exec.php",
        'name="csrf_token"',
        "gpu_tuner_csrf",
        "action: 'status'",
        'id="gpu-tuner-webui-link"',
        "data.live_url",
        "data.webui_url",
        "serviceAction('start')",
        "serviceAction('stop')",
        "serviceAction('restart')",
        "action: 'set-password'",
        "action: 'logs'",
    ):
        require(required in body, f"Page missing {required!r}")
    require("docker exec" not in page_text.lower(), "Page must not reference Docker")

    update_php = (ROOT / "plugin/emhttp/plugins/gpu-tuner/include/update.php").read_text()
    for required in (
        "GPU_TUNER_UNRAID_HELPER",
        "GPU_TUNER_DATA_DIR",
        "[$helper, 'validate-url']",
        "proc_open",
        "#default",
        "write_log",
    ):
        require(required in update_php, f"update.php missing {required!r}")

    exec_php = (ROOT / "plugin/emhttp/plugins/gpu-tuner/include/exec.php").read_text()
    for required in (
        "GPU_TUNER_UNRAID_HELPER",
        "GPU_TUNER_DATA_DIR",
        "GPU_TUNER_RC_SCRIPT",
        "GPU_TUNER_LOG_FILE",
        "GPU_TUNER_VAR_INI",
        "detect-ip",
        "webui_url",
        "hash_equals",
        "'status', 'start', 'stop', 'restart', 'set-password', 'logs'",
        "$_POST['gpu_tuner_csrf']",
        "'set-password'",
        "/ui/.config/gpu-tuner/password.hash",
        "rc.gpu-tuner",
        "/var/log/gpu-tuner.log",
    ):
        require(required in exec_php, f"exec.php missing {required!r}")
    require("shell_exec" not in exec_php and "system(" not in exec_php, "exec.php must not use a shell")

    login_html = (ROOT / "web/login.html").read_text()
    require("gpu-tuner-reset-password" in login_html, "Login page must show native reset command")
    require("docker exec" not in login_html, "Login page must not show Docker command")
    require("gpu-tuner-entrypoint" not in login_html, "Login page must not reference container entrypoint")

    server_py = (ROOT / "gpu_tuner/server.py").read_text()
    require("HOST_CONTAINERNAME" not in server_py, "Server must not read Docker container name")
    require("gpu-tuner-entrypoint" not in server_py, "Server must not reference container entrypoint")


def check_ca_xml(data, filename):
    root = ET.fromstring(data)
    if root.tag == "CommunityApplications":
        require((root.findtext("Profile") or "").strip(), f"{filename}: missing Profile")
        require(
            root.findtext("Icon") == "https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/icon.png",
            f"{filename}: Icon must point to the public plugin icon",
        )
        return
    require(root.tag == "Plugin", f"{filename}: expected Plugin root")
    for tag in ("Name", "PluginURL", "Support", "Project", "Overview", "Category", "Icon", "License"):
        require((root.findtext(tag) or "").strip(), f"{filename}: missing {tag}")
    require(
        root.findtext("PluginURL") == PLG_URL,
        f"{filename}: PluginURL must match the plugin manifest URL",
    )
    require(
        root.findtext("Support").startswith("https://github.com/0sy/gpu-tuner-unraid-plugin"),
        f"{filename}: Support must point to the plugin repository",
    )
    require(
        root.findtext("Icon") == "https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/icon.png",
        f"{filename}: Icon must point to the public plugin icon",
    )


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "gpu-tuner-release-check"})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = response.read(MAX_BYTES + 1)
        require(len(data) <= MAX_BYTES, "Public asset exceeds size limit")
        return data, response.headers.get_content_type()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", action="store_true", help="Require public URLs to work after publication")
    args = parser.parse_args()
    icon = (ROOT / "icon.png").read_bytes()
    check_png(icon)
    version = check_plg((ROOT / "gpu-tuner.plg").read_bytes())
    check_page_and_scripts()
    check_ca_xml((ROOT / "ca_profile.xml").read_bytes(), "ca_profile.xml")
    check_ca_xml((ROOT / "plugins/gpu-tuner-plugin.xml").read_bytes(), "plugins/gpu-tuner-plugin.xml")
    print(f"PASS: valid native plugin {version}, page, login command, CA metadata and PNG icon")
    if args.public:
        public, content_type = fetch(ICON_URL)
        require(content_type == "image/png", "Public icon must be served as image/png")
        check_png(public)
        require(public == icon, "Public icon differs from the release checkout; push icon.png first")
        plg, _ = fetch(PLG_URL)
        public_version = check_plg(plg)
        require(public_version == version, "Public .plg version differs from the release checkout")
        for filename in ("ca_profile.xml", "plugins/gpu-tuner-plugin.xml"):
            check_ca_xml(fetch(BASE + filename)[0], filename)
        print("PASS: anonymous public icon, .plg and CA metadata match the release checkout")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ET.ParseError) as error:
        raise SystemExit(f"FAIL: {error}")
