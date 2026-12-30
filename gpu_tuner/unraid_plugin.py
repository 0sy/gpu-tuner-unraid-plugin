"""Unraid plugin runtime for GPU Tuner.

The plugin runs natively on Unraid instead of in a container:

* Persistent settings, GPU state and WebUI credentials live under
  ``/boot/config/plugins/gpu-tuner/`` (the USB flash drive).
* Code is installed read-only under ``/usr/local/lib/gpu-tuner/``.
* ``supervise`` starts the root ``gpu-tunerd`` and the unprivileged WebUI,
  restores automatic fan control on shutdown, and exits if either child dies.
* Password hashing/reset helpers are used by the Unraid settings page and the
  interactive recovery command, and never store plaintext passwords.
"""
from __future__ import annotations

import argparse
import getpass
import ipaddress
import json
import os
import pwd
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

from .password_auth import hash_password, valid_password_hash, validate_password

PLUGIN_NAME = "gpu-tuner"
DEFAULT_DATA_DIR = "/boot/config/plugins/gpu-tuner"
DEFAULT_RUN_DIR = "/run/gpu-tuner"
DEFAULT_LIB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PORT = 8765
DEFAULT_UI_USER = "gpu-tuner"
CONFIG_NAME = "gpu-tuner.cfg"
PLUGIN_KEYS = ("PORT", "PUBLIC_URL", "LAN_IP", "BIND_IP")


# ── filesystem helpers ──────────────────────────────────────────────────────────────────────
def _chmod(path, mode):
    # The Unraid flash drive is FAT: chmod/chown are best effort there, while they matter for
    # separate data directories and are verified by the non-root WebUI process.
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _chown(path, uid, gid):
    if os.geteuid() != 0:
        return
    try:
        os.chown(path, uid, gid)
    except OSError:
        pass


def resolve_ui_account(name=DEFAULT_UI_USER):
    """Return (uid, gid) for the dedicated unprivileged WebUI account."""
    try:
        entry = pwd.getpwnam(name)
        return entry.pw_uid, entry.pw_gid
    except KeyError:
        if os.geteuid() != 0:
            # Tests and unprivileged development runs use the invoking account.
            return os.getuid(), os.getgid()
        raise RuntimeError(
            f"GPU Tuner service account {name!r} does not exist; reinstall the plugin"
        ) from None


def data_paths(data_dir):
    data_dir = os.path.abspath(data_dir)
    return {
        "root": data_dir,
        "config": os.path.join(data_dir, "config"),
        "state": os.path.join(data_dir, "state"),
        "ui": os.path.join(data_dir, "ui"),
        "daemon_config": os.path.join(data_dir, "config", "config.json"),
        "daemon_state": os.path.join(data_dir, "state", "state.json"),
        "credential_dir": os.path.join(data_dir, "ui", ".config", "gpu-tuner"),
        "password": os.path.join(data_dir, "ui", ".config", "gpu-tuner", "password.hash"),
    }


def _fchmod(handle, mode):
    try:
        os.fchmod(handle.fileno(), mode)
    except OSError:
        pass


def _fchown(handle, uid, gid):
    if os.geteuid() != 0 or uid is None:
        return
    try:
        os.fchown(handle.fileno(), uid, gid)
    except OSError:
        pass


def _write_bytes_atomic(path, data, mode=0o600, uid=None, gid=None):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            _fchmod(handle, mode)
            _fchown(handle, uid, gid)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _ensure_directory(path, mode=0o700, uid=None, gid=None):
    """Create/validate one real directory, refusing symlinks or file replacements."""
    if os.path.lexists(path):
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise RuntimeError(f"Refusing unsafe plugin path (not a real directory): {path}")
    else:
        os.makedirs(path, mode=mode, exist_ok=True)
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise RuntimeError(f"Refusing unsafe plugin path (not a real directory): {path}")
    if uid is not None:
        _chown(path, uid, gid if gid is not None else uid)
    _chmod(path, mode)
    return path


def _read_regular_file(path, max_bytes=1024 * 1024):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = None
            data = handle.read(max_bytes + 1)
        return data if len(data) <= max_bytes else None
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)


def _write_json(path, document, mode):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w") as handle:
            _fchmod(handle, mode)
            json.dump(document, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


RUNTIME_UI_DIR = "ui"
RUNTIME_PERSISTENT_FILES = (
    "password.hash",
    "hosts.json",
    "browser-sessions.json",
)
RUNTIME_FILE_LIMIT = 1024 * 1024


def runtime_ui_home(run_dir=None):
    override = os.environ.get("GPU_TUNER_UI_HOME", "").strip()
    if override and os.geteuid() != 0:
        # Development/test override. The root supervisor ignores it and always uses run_dir.
        return os.path.abspath(override)
    return os.path.join(run_dir or DEFAULT_RUN_DIR, RUNTIME_UI_DIR)


def _copy_regular_file(src, dst, mode, ui_uid, ui_gid):
    data = _read_regular_file(src, RUNTIME_FILE_LIMIT)
    if data is None:
        return None
    _write_bytes_atomic(dst, data, mode, ui_uid, ui_gid)
    _chmod(dst, mode)
    return data


def _copy_ssh_tree(src, dst, ui_uid, ui_gid):
    if not os.path.isdir(src) or os.path.islink(src):
        return
    os.makedirs(dst, mode=0o700, exist_ok=True)
    _chown(dst, ui_uid, ui_gid)
    _chmod(dst, 0o700)
    for root, dirs, files in os.walk(src, followlinks=False):
        relative = os.path.relpath(root, src)
        target_root = dst if relative == "." else os.path.join(dst, relative)
        for name in list(dirs):
            source_path = os.path.join(root, name)
            if os.path.islink(source_path):
                dirs.remove(name)
                continue
            target_path = os.path.join(target_root, name)
            os.makedirs(target_path, mode=0o700, exist_ok=True)
            _chown(target_path, ui_uid, ui_gid)
            _chmod(target_path, 0o700)
        for name in files:
            source_path = os.path.join(root, name)
            if os.path.islink(source_path):
                continue
            data = _read_regular_file(source_path, RUNTIME_FILE_LIMIT)
            if data is None:
                continue
            target_path = os.path.join(target_root, name)
            _write_bytes_atomic(target_path, data, 0o600, ui_uid, ui_gid)
            _chmod(target_path, 0o600)


def prepare_ui_runtime(paths, run_dir, ui_uid, ui_gid):
    """Create a writable runtime HOME for the unprivileged WebUI.

    Unraid's FAT flash mount is not traversable by the service account. Persistent credentials
    stay on flash and are copied into tmpfs under ``/run/gpu-tuner/ui`` for the WebUI
    process. Browser sessions are copied back to flash by the root supervisor.
    """
    home = runtime_ui_home(run_dir)
    if os.path.lexists(home):
        if os.path.islink(home) or not os.path.isdir(home):
            os.unlink(home)
        else:
            shutil.rmtree(home, ignore_errors=True)
    os.makedirs(home, mode=0o700, exist_ok=True)
    _chown(home, ui_uid, ui_gid)
    _chmod(home, 0o700)

    dot_config = os.path.join(home, ".config")
    config_dir = os.path.join(dot_config, "gpu-tuner")
    for directory in (dot_config, config_dir):
        os.makedirs(directory, mode=0o700, exist_ok=True)
        _chown(directory, ui_uid, ui_gid)
        _chmod(directory, 0o700)

    for name in RUNTIME_PERSISTENT_FILES:
        _copy_regular_file(
            os.path.join(paths["credential_dir"], name),
            os.path.join(config_dir, name),
            0o600,
            ui_uid,
            ui_gid,
        )
    _copy_ssh_tree(
        os.path.join(paths["credential_dir"], "ssh"),
        os.path.join(config_dir, "ssh"),
        ui_uid,
        ui_gid,
    )
    return home, config_dir


def sync_browser_sessions_to_flash(runtime_config, paths, previous):
    _ensure_directory(paths["credential_dir"], 0o700)
    runtime_path = os.path.join(runtime_config, "browser-sessions.json")
    data = _read_regular_file(runtime_path, 256 * 1024)
    if data is None or data == previous:
        return previous
    flash_path = os.path.join(paths["credential_dir"], "browser-sessions.json")
    existing = _read_regular_file(flash_path, 256 * 1024)
    if existing != data:
        _write_bytes_atomic(flash_path, data, 0o600)
    return data


def sync_password_to_runtime(stored, ui_uid, ui_gid):
    runtime_config = os.path.join(
        runtime_ui_home(DEFAULT_RUN_DIR), ".config", "gpu-tuner"
    )
    if not os.path.isdir(runtime_config) or os.path.islink(runtime_config):
        return
    if os.path.islink(os.path.dirname(runtime_config)):
        return
    _write_bytes_atomic(
        os.path.join(runtime_config, "password.hash"),
        (stored + "\n").encode("ascii"),
        0o600,
        ui_uid,
        ui_gid,
    )


def initialize_data(data_dir, ui_uid, ui_gid):
    """Create persistent directories and the daemon config without losing user data."""
    paths = data_paths(data_dir)
    _ensure_directory(paths["root"], 0o711, 0, 0)

    for key in ("config", "state"):
        _ensure_directory(paths[key], 0o700, 0, 0)

    _ensure_directory(paths["ui"], 0o700, ui_uid, ui_gid)

    for directory in (
        os.path.join(paths["ui"], ".config"),
        paths["credential_dir"],
    ):
        _ensure_directory(directory, 0o700, ui_uid, ui_gid)

    config_path = paths["daemon_config"]
    if os.path.lexists(config_path):
        info = os.lstat(config_path)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise RuntimeError(f"Refusing unsafe daemon config path: {config_path}")
        raw = _read_regular_file(config_path, 64 * 1024)
        try:
            config = json.loads(raw) if raw is not None else None
        except (ValueError, UnicodeError):
            config = None
        if isinstance(config, dict) and config.get("allowed_uid") != ui_uid:
            # The socket is restricted to this uid; keep it in sync with the WebUI account.
            config["allowed_uid"] = ui_uid
            _write_json(config_path, config, 0o600)
    else:
        config = {
            "allowed_uid": ui_uid,
            "gpu_budget_w": None,
            "interval_s": 2.0,
        }
        fd = os.open(
            config_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(fd, "w") as handle:
            json.dump(config, handle, indent=2)
            handle.write("\n")
    _chmod(config_path, 0o600)
    return paths


def validate_existing_state(data_dir):
    """Refuse to start if persistent GPU settings are structurally unreadable."""
    path = data_paths(data_dir)["daemon_state"]
    if not os.path.lexists(path):
        return
    raw = _read_regular_file(path, 1024 * 1024)
    if raw is None:
        raise RuntimeError(f"Cannot read state file {path}")
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError(f"Invalid state file {path}: {exc}") from None

    if (
        not isinstance(doc, dict)
        or doc.get("version") != 1
        or not isinstance(doc.get("gpus"), dict)
    ):
        raise RuntimeError(
            f"Invalid state file {path}: expected version 1 with a GPUs object"
        )

    for uuid, settings in doc["gpus"].items():
        if not isinstance(uuid, str) or not uuid:
            raise RuntimeError(f"Invalid GPU identifier in {path}")
        if not isinstance(settings, dict):
            raise RuntimeError(f"Invalid settings for {uuid}: expected an object")
        if "power_w" in settings:
            watts = settings["power_w"]
            if watts is not None and (
                isinstance(watts, bool)
                or not isinstance(watts, int)
                or watts <= 0
            ):
                raise RuntimeError(f"Invalid power_w for {uuid}")
        if "clock_cap_mhz" in settings:
            clock = settings["clock_cap_mhz"]
            if clock is not None and (
                isinstance(clock, bool)
                or not isinstance(clock, int)
                or clock <= 0
            ):
                raise RuntimeError(f"Invalid clock_cap_mhz for {uuid}")
        if "fan" in settings:
            fan = settings["fan"]
            if not isinstance(fan, dict):
                raise RuntimeError(f"Invalid fan settings for {uuid}")
            if "mode" in fan and fan["mode"] not in ("auto", "curve", "manual"):
                raise RuntimeError(f"Invalid fan mode for {uuid}")
            if "curve" in fan:
                curve = fan["curve"]
                if not isinstance(curve, list) or not curve:
                    raise RuntimeError(f"Invalid fan curve for {uuid}")
                for point in curve:
                    if (
                        not isinstance(point, (list, tuple))
                        or len(point) != 2
                        or any(
                            isinstance(value, bool) or not isinstance(value, int)
                            for value in point
                        )
                    ):
                        raise RuntimeError(f"Invalid fan curve point for {uuid}")
            if "manual_pct" in fan:
                pct = fan["manual_pct"]
                if (
                    isinstance(pct, bool)
                    or not isinstance(pct, int)
                    or not 0 <= pct <= 100
                ):
                    raise RuntimeError(f"Invalid manual_pct for {uuid}")


# ── plugin settings (.cfg on flash) ─────────────────────────────────────────────────────────
def parse_ini_text(text):
    """Parse the simple KEY="value" files written by Unraid's update.php."""
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]+", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        values[key] = value
    return values


def validate_public_url(value):
    from .server import public_url_host

    if not value:
        return ""
    public_url_host(value)
    return value


def load_plugin_settings(path):
    settings = {"PORT": str(DEFAULT_PORT), "PUBLIC_URL": "", "LAN_IP": "", "BIND_IP": ""}
    if not os.path.lexists(path):
        return settings
    raw_bytes = _read_regular_file(path, 64 * 1024)
    if raw_bytes is None:
        raise RuntimeError(f"Cannot read plugin settings {path}")
    try:
        raw = raw_bytes.decode("utf-8")
    except UnicodeError as exc:
        raise RuntimeError(f"Cannot read plugin settings {path}: {exc}") from None

    parsed = parse_ini_text(raw)
    port_text = parsed.get("PORT", str(DEFAULT_PORT)).strip()
    if not re.fullmatch(r"[0-9]{1,5}", port_text):
        raise RuntimeError(f"Invalid PORT in {path}: {port_text!r}")
    port = int(port_text)
    if not 1024 <= port <= 65535:
        raise RuntimeError(f"Invalid PORT in {path}: must be 1024-65535")
    settings["PORT"] = str(port)

    public_url = parsed.get("PUBLIC_URL", "").strip()
    if public_url:
        try:
            validate_public_url(public_url)
        except ValueError as exc:
            raise RuntimeError(f"Invalid PUBLIC_URL in {path}: {exc}") from None
    settings["PUBLIC_URL"] = public_url

    lan_ip = parsed.get("LAN_IP", "").strip()
    if lan_ip:
        address = _usable_lan_ipv4(lan_ip)
        if address is None:
            raise RuntimeError(
                f"Invalid LAN_IP in {path}: must be a usable IPv4 address"
            ) from None
        lan_ip = str(address)
    settings["LAN_IP"] = lan_ip

    bind_ip = parsed.get("BIND_IP", "").strip()
    if bind_ip:
        address = _valid_bind_ipv4(bind_ip)
        if address is None:
            raise RuntimeError(
                f"Invalid BIND_IP in {path}: must be 0.0.0.0, 127.0.0.1, or a usable IPv4 address"
            ) from None
        bind_ip = str(address)
    settings["BIND_IP"] = bind_ip
    return settings


# ── password helpers ────────────────────────────────────────────────────────────────────────
def validate_password_file(data_dir):
    path = data_paths(data_dir)["password"]
    if not os.path.lexists(path):
        return False
    raw = _read_regular_file(path, 256)
    if raw is None:
        raise RuntimeError("WebUI password file is not a regular file")
    try:
        stored = raw.decode("ascii").strip()
    except UnicodeError:
        raise RuntimeError("WebUI password hash is invalid") from None
    if not valid_password_hash(stored):
        raise RuntimeError("WebUI password hash is invalid")
    return True


def set_password(data_dir, password, ui_uid, ui_gid):
    """Atomically write a new password hash; the plaintext is never persisted."""
    validate_password(password)
    paths = data_paths(data_dir)
    directory = paths["credential_dir"]
    _ensure_directory(paths["root"], 0o711, 0, 0)
    _ensure_directory(paths["ui"], 0o700, ui_uid, ui_gid)
    _ensure_directory(os.path.dirname(directory), 0o700, ui_uid, ui_gid)
    _ensure_directory(directory, 0o700, ui_uid, ui_gid)

    stored = hash_password(password)
    fd, temporary = tempfile.mkstemp(prefix=".password-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            _fchmod(handle, 0o600)
            if os.geteuid() == 0:
                try:
                    os.fchown(handle.fileno(), ui_uid, ui_gid)
                except OSError:
                    pass
            handle.write(stored + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, paths["password"])
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    _chown(paths["password"], ui_uid, ui_gid)
    _chmod(paths["password"], 0o600)
    try:
        sync_password_to_runtime(stored, ui_uid, ui_gid)
    except OSError as exc:
        raise RuntimeError(
            f"Password saved, but the running WebUI could not be updated: {exc}"
        ) from None


def reset_password(data_dir, ui_user=DEFAULT_UI_USER):
    if not sys.stdin.isatty():
        raise RuntimeError(
            "Password reset requires an interactive terminal; run gpu-tuner-reset-password "
            "in Terminal"
        )
    password = getpass.getpass("New WebUI password: ")
    if password != getpass.getpass("Confirm new password: "):
        raise ValueError("Passwords do not match; password unchanged")
    ui_uid, ui_gid = resolve_ui_account(ui_user)
    set_password(data_dir, password, ui_uid, ui_gid)
    print("WebUI password reset. Sign in with the new password; no restart needed.", flush=True)


# ── networking ──────────────────────────────────────────────────────────────────────────────
_UNUSABLE_IPV4_NETWORKS = (ipaddress.IPv4Network("0.0.0.0/8"),)


def _usable_lan_ipv4(value):
    """Return a parsed IPv4 address suitable for browser Host/Origin checks, or None."""
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except ValueError:
        return None
    if (
        address.is_loopback
        or address.is_unspecified
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or any(address in network for network in _UNUSABLE_IPV4_NETWORKS)
    ):
        return None
    return address


def _valid_bind_ipv4(value):
    """Validate a WebUI listen address: 0.0.0.0, 127.0.0.1 or a usable host IPv4."""
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except ValueError:
        return None
    if address.is_unspecified:
        return address if str(address) == "0.0.0.0" else None
    if address.is_loopback:
        return address if str(address) == "127.0.0.1" else None
    return _usable_lan_ipv4(str(address))


def resolve_bind_addresses(settings, lan_ip):
    """Return (listen_ip, advertised_ip) for the WebUI.

    BIND_IP defaults to the host's detected/configured LAN IP. An explicit usable
    non-loopback BIND_IP is also advertised for Host/Origin checks and the settings link;
    0.0.0.0 and 127.0.0.1 keep the detected host IP as the advertised address.
    """
    bind_setting = settings.get("BIND_IP", "")
    if bind_setting:
        listen_ip = bind_setting
        address = ipaddress.IPv4Address(bind_setting)
        if address.is_unspecified or address.is_loopback:
            advertised_ip = lan_ip
        else:
            advertised_ip = bind_setting
    else:
        listen_ip = lan_ip or "127.0.0.1"
        advertised_ip = lan_ip
    return listen_ip, advertised_ip


def detect_lan_ip(configured=""):
    if configured:
        address = _usable_lan_ipv4(configured)
        if address is None:
            raise ValueError("LAN_IP must be a usable IPv4 address")
        return str(address)

    candidates = []
    try:
        output = subprocess.run(
            ["ip", "-4", "route", "get", "1.1.1.1"],
            capture_output=True, text=True, timeout=3, check=False,
        ).stdout
        match = re.search(r"\bsrc\s+(\d+\.\d+\.\d+\.\d+)", output)
        if match:
            candidates.append(match.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        output = subprocess.run(
            ["ip", "-4", "-o", "addr", "show", "scope", "global"],
            capture_output=True, text=True, timeout=3, check=False,
        ).stdout
        candidates.extend(re.findall(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", output))
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        output = subprocess.run(
            ["hostname", "-i"], capture_output=True, text=True, timeout=3, check=False
        ).stdout
        candidates.extend(output.split())
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        for info in socket.getaddrinfo(
            socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM
        ):
            candidates.append(info[4][0])
    except OSError:
        pass

    for candidate in candidates:
        address = _usable_lan_ipv4(candidate)
        if address is not None:
            return str(address)
    return ""


# ── supervisor ──────────────────────────────────────────────────────────────────────────────
def _restore_fans(lib_dir):
    print("Supervisor: restoring NVIDIA automatic fan control", flush=True)
    try:
        subprocess.run(
            [sys.executable, "-I", os.path.join(lib_dir, "gpu-tunerd"), "--restore-fans"],
            timeout=15,
            check=True,
        )
    except Exception as exc:  # noqa: BLE001 — a stop hook must not leave children behind
        print(f"Supervisor: fan restoration failed: {exc}", flush=True)


def _remove_stale_socket(socket_path):
    try:
        if stat.S_ISSOCK(os.lstat(socket_path).st_mode):
            os.unlink(socket_path)
    except FileNotFoundError:
        pass


def supervise(data_dir, config_path, lib_dir, socket_path, ui_user=DEFAULT_UI_USER):
    ui_uid, ui_gid = resolve_ui_account(ui_user)
    paths = initialize_data(data_dir, ui_uid, ui_gid)
    validate_existing_state(data_dir)
    if not validate_password_file(data_dir):
        print(
            "Supervisor: no WebUI password is set yet; set one in Settings -> GPU Tuner",
            flush=True,
        )

    settings = load_plugin_settings(config_path)
    port = int(settings["PORT"])
    lan_ip = detect_lan_ip(settings["LAN_IP"])
    bind_ip, advertised_ip = resolve_bind_addresses(settings, lan_ip)

    run_dir = os.path.dirname(socket_path) or DEFAULT_RUN_DIR
    os.makedirs(run_dir, exist_ok=True)
    _chmod(run_dir, 0o711)
    runtime_home, runtime_config = prepare_ui_runtime(
        paths, run_dir, ui_uid, ui_gid
    )

    # The container package used an initial-password variable. The native plugin sets the
    # password through its settings page, so never let an inherited stale value reach children.
    os.environ.pop("GPU_TUNER_INITIAL_PASSWORD", None)

    # Do not pass the supervisor's full root environment to children. In particular the
    # unprivileged WebUI must not inherit unrelated Unraid/WebGUI environment variables.
    def base_child_env():
        child_env = {}
        for name in (
            "PATH", "LANG", "LC_ALL", "LANGUAGE", "TZ", "LD_LIBRARY_PATH",
        ):
            value = os.environ.get(name)
            if value:
                child_env[name] = value
        child_env.setdefault(
            "PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        )
        child_env.setdefault("LANG", "C.UTF-8")
        return child_env

    daemon_env = base_child_env()
    daemon_env["HOME"] = os.environ.get("HOME", "/root")

    ui_env = base_child_env()
    ui_env["HOME"] = runtime_home
    ui_env["GPU_TUNER_BIND"] = bind_ip
    ui_env["GPU_TUNER_DESKTOP_AUTH"] = "0"
    ui_env["GPU_TUNER_HOSTS_DISPLAY_PATH"] = os.path.join(
        paths["credential_dir"], "hosts.json"
    )
    ui_env["GPU_TUNER_CONFIG_DISPLAY_PATH"] = paths["daemon_config"]
    ui_env["GPU_TUNER_UI_RESTART_CMD"] = "/etc/rc.d/rc.gpu-tuner restart"
    ui_env["GPU_TUNER_DAEMON_RESTART_CMD"] = "/etc/rc.d/rc.gpu-tuner restart"
    ui_env["GPU_TUNER_DAEMON_LOG_CMD"] = "tail -n 5 /var/log/gpu-tuner.log"
    ui_env["GPU_TUNER_HOSTS_CHECK_CMD"] = ""
    ui_env["GPU_TUNER_CONFIG_USE_SUDO"] = "0"
    ui_env["GPU_TUNER_CONFIG_DIR_MODE"] = "700"
    if advertised_ip:
        ui_env["GPU_TUNER_LAN_IP"] = advertised_ip
    if settings["PUBLIC_URL"]:
        ui_env["GPU_TUNER_PUBLIC_URL"] = settings["PUBLIC_URL"]

    _remove_stale_socket(socket_path)

    daemon_cmd = [
        sys.executable, "-I", os.path.join(lib_dir, "gpu-tunerd"),
        "--config", paths["daemon_config"],
        "--state", paths["daemon_state"],
        "--socket", socket_path,
    ]
    ui_cmd = [
        sys.executable, "-I", os.path.join(lib_dir, "gpu-tuner"), "serve",
        "--socket", socket_path,
        "--hosts", os.path.join(runtime_config, "hosts.json"),
        "--port", str(port),
    ]

    def drop_privileges():
        os.umask(0o077)
        if os.geteuid() == 0:
            os.setgroups([])
            os.setgid(ui_gid)
            os.setuid(ui_uid)

    stopping = [False]
    children = []

    def stop(_sig=None, _frame=None):
        stopping[0] = True
        for child in children:
            if child.poll() is None:
                try:
                    child.terminate()
                except OSError:
                    pass

    old_sigterm = signal.signal(signal.SIGTERM, stop)
    old_sigint = signal.signal(signal.SIGINT, stop)
    session_sync = _read_regular_file(
        os.path.join(runtime_config, "browser-sessions.json"), 256 * 1024
    )
    result = 0
    try:
        daemon = subprocess.Popen(daemon_cmd, env=daemon_env)
        children.append(daemon)
        for _ in range(100):
            if stopping[0] or daemon.poll() is not None:
                break
            if os.path.exists(socket_path):
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("Daemon socket did not appear")
        if stopping[0]:
            return 0
        if daemon.poll() is not None:
            raise RuntimeError(
                f"Daemon exited before socket became ready (status {daemon.returncode})"
            )

        ui = subprocess.Popen(
            ui_cmd,
            env=ui_env,
            preexec_fn=drop_privileges if os.geteuid() == 0 else None,
        )
        children.append(ui)
        print(
            f"Supervisor: daemon and UI started on port {port}"
            + (f" (bind {bind_ip}, LAN IP {advertised_ip})" if advertised_ip else f" (bind {bind_ip})"),
            flush=True,
        )

        while not stopping[0]:
            for child in children:
                if child.poll() is not None:
                    print(
                        f"Supervisor: child PID {child.pid} exited with {child.returncode}",
                        flush=True,
                    )
                    result = 1
                    stopping[0] = True
                    break
            try:
                session_sync = sync_browser_sessions_to_flash(
                    runtime_config, paths, session_sync
                )
            except OSError as exc:
                print(f"Supervisor: failed to persist browser sessions: {exc}", flush=True)
            time.sleep(0.5)
    finally:
        stop()
        for child in children:
            if child.poll() is None:
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        try:
            sync_browser_sessions_to_flash(runtime_config, paths, session_sync)
        except OSError as exc:
            print(f"Supervisor: failed to persist browser sessions: {exc}", flush=True)
        _restore_fans(lib_dir)
        signal.signal(signal.SIGTERM, old_sigterm)
        signal.signal(signal.SIGINT, old_sigint)
    return result


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────
def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="gpu-tuner-unraid",
        description="GPU Tuner Unraid plugin supervisor and helpers",
    )
    parser.add_argument("--data", default=DEFAULT_DATA_DIR, help="persistent plugin data directory")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("init", help="create persistent directories and validate data")
    commands.add_parser("validate-state", help="validate saved GPU state")

    supervise_parser = commands.add_parser("supervise", help="run the daemon and WebUI")
    supervise_parser.add_argument("--config", default=None, help="path to gpu-tuner.cfg")
    supervise_parser.add_argument("--lib", default=DEFAULT_LIB_DIR, help="installed code directory")
    supervise_parser.add_argument(
        "--socket", default=os.path.join(DEFAULT_RUN_DIR, "control.sock"),
        help="daemon control socket path",
    )
    supervise_parser.add_argument("--ui-user", default=DEFAULT_UI_USER)

    for command in ("set-password", "reset-password"):
        password_parser = commands.add_parser(command)
        password_parser.add_argument("--ui-user", default=DEFAULT_UI_USER)

    url_parser = commands.add_parser("validate-url", help="validate a WebUI URL")
    url_parser.add_argument("url", nargs="?")

    ip_parser = commands.add_parser("detect-ip", help="print the detected LAN IPv4 address")
    ip_parser.add_argument("--config", default=None)

    args = parser.parse_args(argv)

    try:
        if args.command == "init":
            ui_uid, ui_gid = resolve_ui_account(DEFAULT_UI_USER)
            initialize_data(args.data, ui_uid, ui_gid)
            validate_existing_state(args.data)
            validate_password_file(args.data)
            print(f"GPU Tuner data initialized in {os.path.abspath(args.data)}")
            return 0

        if args.command == "validate-state":
            validate_existing_state(args.data)
            validate_password_file(args.data)
            return 0

        if args.command == "supervise":
            config_path = args.config or os.path.join(args.data, CONFIG_NAME)
            return supervise(
                args.data, config_path, args.lib, args.socket, args.ui_user
            )

        if args.command == "set-password":
            password = sys.stdin.buffer.read().decode("utf-8")
            ui_uid, ui_gid = resolve_ui_account(args.ui_user)
            set_password(args.data, password, ui_uid, ui_gid)
            print("WebUI password updated. Existing browser sessions must sign in again.")
            return 0

        if args.command == "reset-password":
            reset_password(args.data, args.ui_user)
            return 0

        if args.command == "validate-url":
            value = args.url
            if value is None:
                value = sys.stdin.read().strip()
            validate_public_url(value)
            return 0

        if args.command == "detect-ip":
            configured = ""
            if args.config:
                configured = load_plugin_settings(args.config)["LAN_IP"]
            print(detect_lan_ip(configured))
            return 0
    except (RuntimeError, ValueError, OSError, UnicodeError) as exc:
        print(f"gpu-tuner-unraid: {exc}", file=sys.stderr, flush=True)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
