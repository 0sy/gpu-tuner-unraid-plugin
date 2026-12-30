"""Integration tests for the native Unraid plugin scripts, PLG and PHP helpers."""

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PHP = shutil.which("php")
VERSION = "1.4.0-unraid.1-beta.1"


class ShellSyntaxTests(unittest.TestCase):
    def test_plugin_shell_scripts_are_valid(self):
        scripts = [
            ROOT / "plugin/scripts/install.sh",
            ROOT / "plugin/scripts/remove.sh",
            ROOT / "plugin/rc.d/rc.gpu-tuner",
            ROOT / "plugin/sbin/gpu-tuner-reset-password",
            ROOT / "plugin/emhttp/plugins/gpu-tuner/scripts/apply",
            ROOT / "plugin/emhttp/plugins/gpu-tuner/event/started",
            ROOT / "plugin/emhttp/plugins/gpu-tuner/event/stopping_svcs",
        ]
        for script in scripts:
            with self.subTest(script=script.name):
                self.assertTrue(os.access(script, os.X_OK), f"{script} must be executable")
                result = subprocess.run(
                    ["bash", "-n", str(script)], capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_plg_inline_scripts_are_valid_shell(self):
        text = (ROOT / "gpu-tuner.plg").read_text()
        blocks = []
        marker = "<INLINE><![CDATA["
        index = 0
        while True:
            start = text.find(marker, index)
            if start == -1:
                break
            start += len(marker)
            end = text.find("]]></INLINE>", start)
            self.assertNotEqual(end, -1)
            blocks.append(text[start:end])
            index = end + 1
        self.assertEqual(len(blocks), 2)
        with tempfile.TemporaryDirectory() as temp:
            for number, block in enumerate(blocks):
                script = Path(temp, f"inline-{number}.sh")
                script.write_text(block)
                result = subprocess.run(
                    ["bash", "-n", str(script)], capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)


class PluginInstallScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = str(Path(self.temp.name) / "root")
        self.env = os.environ.copy()
        self.env["GPU_TUNER_INSTALL_ROOT"] = self.root

    def run_script(self, script, *args):
        return subprocess.run(
            ["bash", str(script), *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_install_stops_when_docker_container_version_is_present(self):
        fake_docker = Path(self.temp.name) / "docker"
        fake_docker.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' 'gpu-tuner|ghcr.io/0sy/gpu-tuner-unraid:latest'\n"
        )
        fake_docker.chmod(0o755)
        self.env["GPU_TUNER_DOCKER"] = str(fake_docker)

        result = self.run_script(ROOT / "plugin/scripts/install.sh", VERSION)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GPU Tuner Docker container is still installed", result.stderr)
        self.assertIn("gpu-tuner (ghcr.io/0sy/gpu-tuner-unraid:latest)", result.stderr)
        self.assertIn("stop and remove the container", result.stderr)
        self.assertFalse(Path(self.root, "usr/local/lib/gpu-tuner").exists())
        self.assertFalse(Path(self.root, "boot/config/plugins/gpu-tuner").exists())

    def test_unrelated_docker_container_does_not_block_install(self):
        fake_docker = Path(self.temp.name) / "docker"
        fake_docker.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' 'other|nginx:latest'\n"
        )
        fake_docker.chmod(0o755)
        self.env["GPU_TUNER_DOCKER"] = str(fake_docker)

        result = self.run_script(ROOT / "plugin/scripts/install.sh", VERSION)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(Path(self.root, "usr/local/lib/gpu-tuner/gpu-tuner").is_file())

    def test_install_layout_is_complete_and_idempotent(self):
        result = self.run_script(ROOT / "plugin/scripts/install.sh", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)

        data = Path(self.root, "boot/config/plugins/gpu-tuner")
        lib = Path(self.root, "usr/local/lib/gpu-tuner")
        emhttp = Path(self.root, "usr/local/emhttp/plugins/gpu-tuner")
        rc = Path(self.root, "etc/rc.d/rc.gpu-tuner")
        reset = Path(self.root, "usr/local/sbin/gpu-tuner-reset-password")
        shutdown = Path(self.root, "etc/rc.d/rc.local_shutdown")

        for path in (
            lib / "gpu-tuner",
            lib / "gpu-tunerd",
            lib / "gpu-tuner-unraid",
            lib / "pynvml.py",
            lib / "remove.sh",
            lib / "gpu_tuner/server.py",
            lib / "gpu_tuner/unraid_plugin.py",
            lib / "web/login.html",
            lib / "web/help.js",
            lib / "web/config.js",
            lib / "web/help.en.json",
            lib / "web/info.en.json",
            lib / "gpu_tuner/configcheck.py",
            lib / "examples/hosts.example.json",
            emhttp / "GPUTuner.page",
            emhttp / "default.cfg",
            emhttp / "icon.png",
            emhttp / "gpu-tuner.png",
            emhttp / "include/update.php",
            emhttp / "include/exec.php",
            emhttp / "scripts/apply",
            emhttp / "event/started",
            emhttp / "event/stopping_svcs",
            rc,
            reset,
            data / "gpu-tuner.cfg",
            data / "config/config.json",
            shutdown,
        ):
            self.assertTrue(path.is_file(), f"missing installed file {path}")

        for executable in (
            lib / "gpu-tuner",
            lib / "gpu-tunerd",
            lib / "gpu-tuner-unraid",
            lib / "remove.sh",
            emhttp / "scripts/apply",
            emhttp / "event/started",
            emhttp / "event/stopping_svcs",
            rc,
            reset,
        ):
            self.assertTrue(os.access(executable, os.X_OK), f"not executable: {executable}")

        self.assertEqual((emhttp / "icon.png").read_bytes(), (ROOT / "icon.png").read_bytes())
        self.assertEqual(
            (emhttp / "gpu-tuner.png").read_bytes(), (ROOT / "icon.png").read_bytes()
        )
        self.assertTrue(shutdown.read_text().startswith("#!/bin/bash\n"))
        self.assertEqual(shutdown.read_text().count("rc.gpu-tuner stop"), 1)
        self.assertIn(f"{self.root}/etc/rc.d/rc.gpu-tuner stop", shutdown.read_text())
        self.assertIn('PORT="8765"', (data / "gpu-tuner.cfg").read_text())

        # Re-running install must preserve user settings and not duplicate the shutdown hook.
        cfg = data / "gpu-tuner.cfg"
        cfg.write_text('PORT="9001"\nPUBLIC_URL=""\nLAN_IP="192.168.1.9"\n')
        old_archive = data / f"source-0.0.0.tar.gz"
        current_archive = data / f"source-{VERSION}.tar.gz"
        old_archive.write_bytes(b"old")
        current_archive.write_bytes(b"current")
        result = self.run_script(ROOT / "plugin/scripts/install.sh", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('PORT="9001"', cfg.read_text())
        self.assertEqual(shutdown.read_text().count("rc.gpu-tuner stop"), 1)
        self.assertFalse(old_archive.exists())
        self.assertTrue(current_archive.exists())

    def test_remove_keeps_persistent_settings(self):
        result = self.run_script(ROOT / "plugin/scripts/install.sh", VERSION)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = Path(self.root, "boot/config/plugins/gpu-tuner")
        cfg = data / "gpu-tuner.cfg"
        cfg.write_text('PORT="9002"\nPUBLIC_URL=""\nLAN_IP=""\n')
        archive = data / f"source-{VERSION}.tar.gz"
        archive.write_bytes(b"cached")
        shutdown = Path(self.root, "etc/rc.d/rc.local_shutdown")
        runtime_secret = Path(self.root, "run/gpu-tuner/ui/.config/gpu-tuner/password.hash")
        runtime_secret.parent.mkdir(parents=True, exist_ok=True)
        runtime_secret.write_text("runtime-only")

        result = self.run_script(ROOT / "plugin/scripts/remove.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        for path in (
            Path(self.root, "usr/local/lib/gpu-tuner"),
            Path(self.root, "usr/local/emhttp/plugins/gpu-tuner"),
            Path(self.root, "etc/rc.d/rc.gpu-tuner"),
            Path(self.root, "usr/local/sbin/gpu-tuner-reset-password"),
            archive,
        ):
            self.assertFalse(path.exists(), f"should be removed: {path}")
        self.assertFalse(runtime_secret.exists())
        self.assertNotIn("gpu-tuner", shutdown.read_text())
        self.assertTrue(cfg.is_file())
        self.assertIn('PORT="9002"', cfg.read_text())
        self.assertTrue((data / "config/config.json").is_file())
        self.assertIn("password hash", result.stdout)


def run_php_driver(driver, env=None):
    with tempfile.NamedTemporaryFile("w", suffix=".php", delete=False) as handle:
        handle.write(driver)
        path = handle.name
    try:
        result = subprocess.run(
            [PHP, path],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result
    finally:
        os.unlink(path)


@unittest.skipUnless(PHP, "php is required for plugin endpoint tests")
class UpdateIncludeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.temp_dir = Path(self.temp.name)
        self.data_dir = self.temp_dir / "data"
        self.data_dir.mkdir()
        self.log = self.temp_dir / "update.log"
        self.stdin_log = self.temp_dir / "helper-stdin.log"
        self.arg_log = self.temp_dir / "helper-args.log"
        self.helper = self.temp_dir / "helper.sh"
        self.helper.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$1\" >> {shlex.quote(str(self.arg_log))}\n"
            f"value=\"$(cat)\"\n"
            f"printf '%s' \"$value\" > {shlex.quote(str(self.stdin_log))}\n"
            "if [ \"$#\" -eq 1 ] && [ \"$1\" = \"validate-url\" ] && "
            "[ \"$value\" = \"https://good.example\" ]; then exit 0; fi\n"
            "exit 1\n"
        )
        self.helper.chmod(0o755)

    def run_include(self, post, keys):
        post_file = self.temp_dir / "post.json"
        keys_file = self.temp_dir / "keys.json"
        post_file.write_text(json.dumps(post))
        keys_file.write_text(json.dumps(keys))
        include = ROOT / "plugin/emhttp/plugins/gpu-tuner/include/update.php"
        driver = f"""<?php
define('GPU_TUNER_UNRAID_HELPER', {json.dumps(str(self.helper))});
define('GPU_TUNER_DATA_DIR', {json.dumps(str(self.data_dir))});
function write_log($message) {{
    file_put_contents({json.dumps(str(self.log))}, $message . "\\n", FILE_APPEND);
}}
$keys = json_decode(file_get_contents({json.dumps(str(keys_file))}), true);
$_POST = json_decode(file_get_contents({json.dumps(str(post_file))}), true);
$save = true;
$default = null;
include {json.dumps(str(include))};
echo json_encode(['post' => $_POST, 'keys' => $keys, 'save' => $save, 'default' => $default]);
"""
        result = run_php_driver(driver)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), result.stdout

    def test_valid_values_are_canonicalized_and_helper_uses_stdin(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "10.0.0.6",
        }
        post = {
            "PORT": "08765",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": " 192.168.1.7 ",
            "BIND_IP": " 0.0.0.0 ",
        }
        data, _ = self.run_include(post, previous)
        self.assertEqual(
            data["post"],
            {
                "PORT": "8765",
                "PUBLIC_URL": "https://good.example",
                "LAN_IP": "192.168.1.7",
                "BIND_IP": "0.0.0.0",
            },
        )
        self.assertEqual(self.arg_log.read_text(), "validate-url\n")
        self.assertEqual(self.stdin_log.read_text(), "https://good.example")

    def test_invalid_values_fall_back_to_previous_without_logging_values(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "10.0.0.6",
        }
        post = {
            "PORT": "80",
            "PUBLIC_URL": "https://bad.example",
            "LAN_IP": "999.1.1.1",
            "BIND_IP": "not-an-ip",
        }
        data, _ = self.run_include(post, previous)
        self.assertEqual(data["post"], previous)
        log = self.log.read_text()
        for key in ("PORT", "PUBLIC_URL", "LAN_IP", "BIND_IP"):
            self.assertIn(f"invalid {key}", log)
        self.assertNotIn("bad.example", log)
        self.assertNotIn("999.1.1.1", log)
        self.assertNotIn("not-an-ip", log)

    def test_unsuitable_lan_ip_falls_back_to_previous(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "10.0.0.6",
        }
        for value in (
            "0.0.0.42",
            "0.0.0.0",
            "127.0.0.1",
            "169.254.1.10",
            "224.0.0.1",
            "255.255.255.255",
        ):
            with self.subTest(value=value):
                data, _ = self.run_include(
                    {
                        "PORT": "9000",
                        "PUBLIC_URL": "https://good.example",
                        "LAN_IP": value,
                        "BIND_IP": "10.0.0.6",
                    },
                    previous,
                )
                self.assertEqual(data["post"]["LAN_IP"], "10.0.0.5")
                self.assertIn("invalid LAN_IP", self.log.read_text())

    def test_unsuitable_bind_ip_falls_back_to_previous(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "10.0.0.6",
        }
        for value in (
            "not-an-ip",
            "0.0.0.42",
            "127.0.0.2",
            "169.254.1.10",
            "224.0.0.1",
            "255.255.255.255",
        ):
            with self.subTest(value=value):
                data, _ = self.run_include(
                    {
                        "PORT": "9000",
                        "PUBLIC_URL": "https://good.example",
                        "LAN_IP": "10.0.0.5",
                        "BIND_IP": value,
                    },
                    previous,
                )
                self.assertEqual(data["post"]["BIND_IP"], "10.0.0.6")
                self.assertIn("invalid BIND_IP", self.log.read_text())

    def test_bind_ip_accepts_loopback_all_and_specific_ip(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "",
        }
        for value in ("", "0.0.0.0", "127.0.0.1", "192.168.1.30"):
            with self.subTest(value=value):
                data, _ = self.run_include(
                    {
                        "PORT": "9000",
                        "PUBLIC_URL": "https://good.example",
                        "LAN_IP": "10.0.0.5",
                        "BIND_IP": value,
                    },
                    previous,
                )
                self.assertEqual(data["post"]["BIND_IP"], value)

    def test_rejects_config_injection_and_strips_unknown_keys(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "",
        }
        hostile = 'https://good.example"\nLAN_IP="1.2.3.4'
        post = {
            "#file": "gpu-tuner/gpu-tuner.cfg",
            "#command": "/plugins/gpu-tuner/scripts/apply",
            "PORT": ["8765"],
            "PUBLIC_URL": hostile,
            "LAN_IP": "",
            "BIND_IP": "",
            "EVIL": "x",
            "#note": "dropped",
        }
        keys = dict(previous, EVIL_KEY="y")
        data, raw = self.run_include(post, keys)
        self.assertNotIn("EVIL", data["post"])
        self.assertNotIn("EVIL_KEY", data["keys"])
        self.assertNotIn("#note", data["post"])
        self.assertTrue(data["save"])
        self.assertEqual(data["post"]["#file"], "gpu-tuner/gpu-tuner.cfg")
        self.assertEqual(data["post"]["#command"], "/plugins/gpu-tuner/scripts/apply")
        self.assertEqual(data["post"]["PORT"], "9000")
        self.assertEqual(data["post"]["PUBLIC_URL"], "https://good.example")
        self.assertEqual(data["post"]["LAN_IP"], "")
        self.assertEqual(data["post"]["BIND_IP"], "")
        self.assertNotIn("\nLAN_IP", raw.replace("\\n", "\n"))

    def test_default_submission_uses_safe_defaults_and_still_validates(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "10.0.0.6",
        }
        post = {
            "#file": "gpu-tuner/gpu-tuner.cfg",
            "#command": "/plugins/gpu-tuner/scripts/apply",
            "#default": "Default",
            "#defaultfile": "/etc/passwd",
            "#defaults[PORT]": "9999",
            "PORT": "80",
            "PUBLIC_URL": "bad",
            "LAN_IP": "bad",
            "BIND_IP": "bad",
        }
        data, _ = self.run_include(post, previous)
        self.assertEqual(
            data["default"],
            {
                "PORT": "8765",
                "PUBLIC_URL": "",
                "LAN_IP": "",
                "BIND_IP": "",
            },
        )
        self.assertEqual(data["post"]["PORT"], "9000")
        self.assertEqual(data["post"]["PUBLIC_URL"], "https://good.example")
        self.assertEqual(data["post"]["LAN_IP"], "10.0.0.5")
        self.assertEqual(data["post"]["BIND_IP"], "10.0.0.6")
        self.assertNotIn("#defaultfile", data["post"])
        self.assertNotIn("#defaults[PORT]", data["post"])
        self.assertIn("invalid PORT", self.log.read_text())

    def test_rejects_other_config_target_and_command(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "10.0.0.6",
        }
        data, _ = self.run_include(
            {
                "#file": "/boot/config/plugins/other/other.cfg",
                "#command": "/plugins/other/scripts/evil",
                "PORT": "9000",
            },
            previous,
        )
        self.assertFalse(data["save"])
        self.assertNotIn("#command", data["post"])
        self.assertIn("unexpected settings file target", self.log.read_text())

        data, _ = self.run_include(
            {
                "#file": "gpu-tuner/gpu-tuner.cfg",
                "#command": "/plugins/other/scripts/evil",
                "#arg[1]": "bad",
                "#section": "evil",
                "#cleanup": "1",
                "PORT": "9000",
            },
            previous,
        )
        self.assertTrue(data["save"])
        self.assertNotIn("#command", data["post"])
        self.assertNotIn("#arg[1]", data["post"])
        self.assertNotIn("#section", data["post"])
        self.assertNotIn("#cleanup", data["post"])
        self.assertIn("unexpected settings command", self.log.read_text())

    def test_whitespace_only_or_empty_url_handling(self):
        previous = {
            "PORT": "9000",
            "PUBLIC_URL": "https://good.example",
            "LAN_IP": "10.0.0.5",
            "BIND_IP": "",
        }
        data, _ = self.run_include(
            {
                "PORT": "9000",
                "PUBLIC_URL": "   ",
                "LAN_IP": "",
                "BIND_IP": "",
            },
            previous,
        )
        self.assertEqual(data["post"]["PUBLIC_URL"], "https://good.example")
        data, _ = self.run_include(
            {
                "PORT": "9000",
                "PUBLIC_URL": "",
                "LAN_IP": "",
                "BIND_IP": "",
            },
            previous,
        )
        self.assertEqual(data["post"]["PUBLIC_URL"], "")
        self.assertEqual(data["post"]["LAN_IP"], "")
        self.assertEqual(data["post"]["BIND_IP"], "")


@unittest.skipUnless(PHP, "php is required for plugin endpoint tests")
class ExecEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.temp_dir = Path(self.temp.name)
        self.data_dir = self.temp_dir / "data"
        self.data_dir.mkdir()
        self.var_ini = self.temp_dir / "var.ini"
        self.var_ini.write_text('csrf_token="tok123"\nother="x"\n')
        self.config_file = self.data_dir / "gpu-tuner.cfg"
        self.config_file.write_text('PORT="8765"\nPUBLIC_URL=""\nLAN_IP=""\nBIND_IP=""\n')
        self.log_file = self.temp_dir / "gpu-tuner.log"
        self.rc_log = self.temp_dir / "rc.log"
        self.rc_flag = self.temp_dir / "running"
        self.rc_script = self.temp_dir / "rc.gpu-tuner"
        self.rc_script.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$1\" >> {shlex.quote(str(self.rc_log))}\n"
            "case \"$1\" in\n"
            f"  status) if [ -f {shlex.quote(str(self.rc_flag))} ]; then "
            "echo 'running (pid 123)'; exit 0; else echo stopped; exit 1; fi;;\n"
            f"  start) echo started; touch {shlex.quote(str(self.rc_flag))}; exit 0;;\n"
            f"  stop) echo stopped; rm -f {shlex.quote(str(self.rc_flag))}; exit 0;;\n"
            f"  restart) echo restarted; touch {shlex.quote(str(self.rc_flag))}; exit 0;;\n"
            "  *) exit 2;;\n"
            "esac\n"
        )
        self.rc_script.chmod(0o755)
        self.argv_log = self.temp_dir / "helper-argv.log"
        self.stdin_log = self.temp_dir / "helper-stdin.log"
        self.helper_fail = self.temp_dir / "helper.fail"
        self.helper = self.temp_dir / "helper.sh"
        self.helper.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$@\" > {shlex.quote(str(self.argv_log))}\n"
            f"cat > {shlex.quote(str(self.stdin_log))}\n"
            f"if [ -f {shlex.quote(str(self.helper_fail))} ]; then "
            "echo 'helper failed' >&2; exit 1; fi\n"
            "if [ \"$#\" -eq 5 ] && [ \"$1\" = \"--data\" ] && "
            f"[ \"$2\" = {shlex.quote(str(self.data_dir))} ] && "
            "[ \"$3\" = \"detect-ip\" ] && [ \"$4\" = \"--config\" ] && "
            f"[ \"$5\" = {shlex.quote(str(self.config_file))} ]; then\n"
            "  echo '192.168.1.50'\n"
            "  exit 0\n"
            "fi\n"
            "if [ \"$#\" -eq 3 ] && [ \"$1\" = \"--data\" ] && "
            f"[ \"$2\" = {shlex.quote(str(self.data_dir))} ] && "
            "[ \"$3\" = \"set-password\" ]; then\n"
            "  echo 'WebUI password updated. Existing browser sessions must sign in again.'\n"
            "  exit 0\n"
            "fi\n"
            "echo 'unexpected helper arguments' >&2\n"
            "exit 64\n"
        )
        self.helper.chmod(0o755)
        self.include = ROOT / "plugin/emhttp/plugins/gpu-tuner/include/exec.php"

    def call(self, post, method="POST", var_ini=True):
        post_file = self.temp_dir / "post.json"
        status_file = self.temp_dir / "status.txt"
        post_file.write_text(json.dumps(post))
        status_file.unlink(missing_ok=True)
        ini_path = str(self.var_ini if var_ini else self.temp_dir / "missing.ini")
        driver = f"""<?php
$statusFile = {json.dumps(str(status_file))};
register_shutdown_function(function () use ($statusFile) {{
    file_put_contents($statusFile, (string) http_response_code());
}});
define('GPU_TUNER_UNRAID_HELPER', {json.dumps(str(self.helper))});
define('GPU_TUNER_DATA_DIR', {json.dumps(str(self.data_dir))});
define('GPU_TUNER_RC_SCRIPT', {json.dumps(str(self.rc_script))});
define('GPU_TUNER_LOG_FILE', {json.dumps(str(self.log_file))});
define('GPU_TUNER_VAR_INI', {json.dumps(ini_path)});
$_SERVER['REQUEST_METHOD'] = {json.dumps(method)};
$_POST = json_decode(file_get_contents({json.dumps(str(post_file))}), true);
include {json.dumps(str(self.include))};
"""
        result = run_php_driver(driver)
        if result.stderr:
            self.fail(f"PHP stderr: {result.stderr}")
        payload = json.loads(result.stdout) if result.stdout else None
        status = int(status_file.read_text()) if status_file.exists() else None
        return status, payload

    def test_rejects_non_post_and_bad_csrf(self):
        status, payload = self.call({}, method="GET")
        self.assertEqual(status, 405)
        self.assertFalse(payload["ok"])
        self.assertFalse(self.rc_log.exists())

        status, payload = self.call({"action": "status", "csrf_token": "wrong"})
        self.assertEqual(status, 403)
        self.assertFalse(payload["ok"])
        self.assertFalse(self.rc_log.exists())

        status, payload = self.call({"action": "status", "csrf_token": "tok123"}, var_ini=False)
        self.assertEqual(status, 403)
        self.assertFalse(self.rc_log.exists())

    def test_accepts_second_token_field_after_unraid_prepend_consumes_csrf_token(self):
        status, payload = self.call({"action": "status", "gpu_tuner_csrf": "tok123"})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["status"], "stopped")

    def test_status_reports_live_webui_link(self):
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["webui_url"], "http://192.168.1.50:8765/")
        self.assertEqual(payload["live_url"], "http://192.168.1.50:8765/")
        self.assertEqual(payload["lan_ip"], "192.168.1.50")
        self.assertEqual(payload["port"], 8765)
        self.assertEqual(payload["public_url"], "")
        self.assertEqual(
            self.argv_log.read_text().splitlines(),
            [
                "--data",
                str(self.data_dir),
                "detect-ip",
                "--config",
                str(self.config_file),
            ],
        )

    def test_status_uses_configured_port_and_public_url(self):
        self.config_file.write_text(
            'PORT="9000"\nPUBLIC_URL="https://gpu-tuner.example.com"\nLAN_IP=""\nBIND_IP=""\n'
        )
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["webui_url"], "https://gpu-tuner.example.com")
        self.assertEqual(payload["live_url"], "http://192.168.1.50:9000/")
        self.assertEqual(payload["port"], 9000)
        self.assertEqual(payload["public_url"], "https://gpu-tuner.example.com")

    def test_status_uses_configured_bind_ip_for_live_link(self):
        self.config_file.write_text(
            'PORT="8765"\nPUBLIC_URL=""\nLAN_IP=""\nBIND_IP="10.0.0.9"\n'
        )
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["bind_ip"], "10.0.0.9")
        self.assertEqual(payload["live_url"], "http://10.0.0.9:8765/")
        self.assertEqual(payload["webui_url"], "http://10.0.0.9:8765/")

    def test_status_handles_all_interfaces_and_loopback_bind_ip(self):
        for bind, expected in (
            ("0.0.0.0", "http://192.168.1.50:8765/"),
            ("127.0.0.1", "http://127.0.0.1:8765/"),
        ):
            with self.subTest(bind=bind):
                self.config_file.write_text(
                    f'PORT="8765"\nPUBLIC_URL=""\nLAN_IP=""\nBIND_IP="{bind}"\n'
                )
                status, payload = self.call(
                    {"action": "status", "csrf_token": "tok123"}
                )
                self.assertEqual(status, 200)
                self.assertEqual(payload["live_url"], expected)

    def test_status_ignores_unsafe_bind_and_public_url(self):
        self.config_file.write_text(
            'PORT="8765"\nPUBLIC_URL="javascript:alert(1)"\nLAN_IP=""\nBIND_IP="bad"\n'
        )
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["webui_url"], "http://192.168.1.50:8765/")
        self.assertEqual(payload["live_url"], "http://192.168.1.50:8765/")
        self.assertEqual(payload["public_url"], "")

    def test_status_ignores_unsafe_public_url_and_falls_back_to_live_ip(self):
        self.config_file.write_text(
            'PORT="8765"\nPUBLIC_URL="javascript:alert(1)"\nLAN_IP=""\nBIND_IP=""\n'
        )
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["webui_url"], "http://192.168.1.50:8765/")
        self.assertEqual(payload["public_url"], "")

    def test_status_start_stop_restart_use_fixed_rc_script(self):
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["running"])
        self.assertFalse(payload["password_set"])
        self.assertEqual(payload["status"], "stopped")

        password = self.data_dir / "ui/.config/gpu-tuner/password.hash"
        password.parent.mkdir(parents=True)
        password.write_text("hash")
        for action, expected_output in (
            ("start", "started"),
            ("restart", "restarted"),
            ("stop", "stopped"),
        ):
            status, payload = self.call({"action": action, "csrf_token": "tok123"})
            self.assertEqual(status, 200)
            self.assertTrue(payload["ok"], payload)
            self.assertEqual(payload["output"], expected_output)
        self.assertEqual(
            self.rc_log.read_text().splitlines(), ["status", "start", "restart", "stop"]
        )

        self.rc_flag.write_text("")
        status, payload = self.call({"action": "status", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["running"])
        self.assertTrue(payload["password_set"])
        self.assertEqual(payload["status"], "running (pid 123)")

        # Request fields cannot override fixed paths.
        status, payload = self.call(
            {
                "action": "status",
                "csrf_token": "tok123",
                "rc": "/tmp/evil",
                "log": "/etc/passwd",
            }
        )
        self.assertEqual(status, 200)
        self.assertEqual(self.rc_log.read_text().splitlines()[-1], "status")

    def test_unknown_action_is_rejected(self):
        status, payload = self.call({"action": "exec", "csrf_token": "tok123"})
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_logs_returns_last_200_lines(self):
        self.log_file.write_text("".join(f"{i}\n" for i in range(1, 206)))
        status, payload = self.call({"action": "logs", "csrf_token": "tok123"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        lines = payload["logs"].splitlines()
        self.assertEqual(len(lines), 200)
        self.assertEqual(lines[0], "6")
        self.assertEqual(lines[-1], "205")
        self.assertNotIn("1\n2\n", payload["logs"])

    def test_set_password_matches_confirm_and_sends_password_only_on_stdin(self):
        password = "Example-Strong-Password-123"
        status, payload = self.call(
            {
                "action": "set-password",
                "csrf_token": "tok123",
                "password": password,
                "confirm": "Different-Strong-Password-456",
            }
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertFalse(self.argv_log.exists())

        for bad_password in ("short", "x" * 10 + "\0" + "y" * 5):
            with self.subTest(password=bad_password):
                status, payload = self.call(
                    {
                        "action": "set-password",
                        "csrf_token": "tok123",
                        "password": bad_password,
                        "confirm": bad_password,
                    }
                )
                self.assertEqual(status, 400)
                self.assertFalse(payload["ok"])
                self.assertFalse(self.argv_log.exists())

        status, payload = self.call(
            {
                "action": "set-password",
                "csrf_token": "tok123",
                "password": password,
                "confirm": password,
            }
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertNotIn(password, json.dumps(payload))
        self.assertEqual(
            self.argv_log.read_text().splitlines(),
            ["--data", str(self.data_dir), "set-password"],
        )
        self.assertEqual(self.stdin_log.read_text(), password)
        self.assertNotIn(password, self.argv_log.read_text())

    def test_set_password_helper_failure_does_not_echo_password(self):
        password = "Example-Strong-Password-123"
        self.helper_fail.write_text("")
        status, payload = self.call(
            {
                "action": "set-password",
                "csrf_token": "tok123",
                "password": password,
                "confirm": password,
            }
        )
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])
        self.assertNotIn(password, json.dumps(payload))
        self.assertEqual(payload["error"], "helper failed")


if __name__ == "__main__":
    unittest.main()
