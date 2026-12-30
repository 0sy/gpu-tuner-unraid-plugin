"""Verify the native plugin never leaks the password and accepts it only on stdin."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpu_tuner.password_auth import verify_password
from gpu_tuner import unraid_plugin


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "gpu-tuner-unraid"
PASSWORD = "Example-Strong-Password-123"


class PasswordEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = str(Path(self.temp.name) / "data")

    def test_supervisor_removes_initial_password_from_environment_and_children(self):
        socket_path = str(Path(self.temp.name) / "control.sock")
        captured = []

        class FakeProcess:
            def __init__(self, pid):
                self.pid = pid
                self.returncode = None

            def poll(self):
                # The daemon stays up; the UI exits so the supervisor shuts down after
                # capturing both child environments.
                if self.pid == 2:
                    self.returncode = 1
                    return 1
                return None

            def terminate(self):
                self.returncode = 0

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.returncode = -9

        runtime_config = Path(self.temp.name) / "ui" / ".config" / "gpu-tuner"

        def fake_popen(command, env=None, **kwargs):
            captured.append({"command": list(command), "env": dict(env or {})})
            if len(captured) == 1:
                Path(socket_path).write_text("socket")
            else:
                runtime_config.mkdir(parents=True, exist_ok=True)
                (runtime_config / "browser-sessions.json").write_text(
                    '[["' + "a" * 64 + '","' + "b" * 64 + '"]]'
                )
            return FakeProcess(len(captured))

        config_path = Path(self.temp.name) / "gpu-tuner.cfg"
        config_path.write_text(
            'PORT="8765"\nPUBLIC_URL="https://gpu-tuner.example.com"\nLAN_IP="192.168.1.20"\n'
        )
        with patch.dict(
            os.environ,
            {
                "GPU_TUNER_INITIAL_PASSWORD": "Example-Old-Initial-Password-123",
                "GPU_TUNER_LEAKED_SECRET": "must-not-reach-children",
            },
        ), patch.object(unraid_plugin, "resolve_ui_account", return_value=(os.getuid(), os.getgid())), \
             patch.object(unraid_plugin, "detect_lan_ip", return_value="192.168.1.20"), \
             patch.object(unraid_plugin, "_restore_fans"), \
             patch.object(unraid_plugin.subprocess, "Popen", side_effect=fake_popen), \
             patch.object(unraid_plugin.time, "sleep"):
            result = unraid_plugin.supervise(
                self.data_dir,
                str(config_path),
                str(ROOT),
                socket_path,
            )
            self.assertNotIn("GPU_TUNER_INITIAL_PASSWORD", os.environ)

        self.assertEqual(result, 1)
        self.assertEqual(len(captured), 2)
        daemon_child, ui_child = captured
        for child in captured:
            self.assertNotIn("GPU_TUNER_INITIAL_PASSWORD", child["env"])
            self.assertNotIn("GPU_TUNER_LEAKED_SECRET", child["env"])
            self.assertEqual(child["command"][1:2], ["-I"])
        self.assertNotIn("GPU_TUNER_BIND", daemon_child["env"])
        self.assertNotIn("GPU_TUNER_DESKTOP_AUTH", daemon_child["env"])
        self.assertEqual(ui_child["env"]["GPU_TUNER_BIND"], "192.168.1.20")
        self.assertEqual(ui_child["env"]["GPU_TUNER_LAN_IP"], "192.168.1.20")
        self.assertEqual(ui_child["env"]["GPU_TUNER_DESKTOP_AUTH"], "0")
        self.assertEqual(
            ui_child["env"]["GPU_TUNER_PUBLIC_URL"], "https://gpu-tuner.example.com"
        )
        self.assertEqual(ui_child["env"]["HOME"], str(Path(self.temp.name) / "ui"))
        self.assertEqual(
            ui_child["env"]["GPU_TUNER_HOSTS_DISPLAY_PATH"],
            str(Path(self.data_dir) / "ui/.config/gpu-tuner/hosts.json"),
        )
        self.assertEqual(
            ui_child["env"]["GPU_TUNER_CONFIG_DISPLAY_PATH"],
            str(Path(self.data_dir) / "config/config.json"),
        )
        self.assertEqual(
            ui_child["env"]["GPU_TUNER_UI_RESTART_CMD"],
            "/etc/rc.d/rc.gpu-tuner restart",
        )
        self.assertEqual(ui_child["env"]["GPU_TUNER_HOSTS_CHECK_CMD"], "")
        self.assertEqual(ui_child["env"]["GPU_TUNER_CONFIG_USE_SUDO"], "0")
        self.assertNotEqual(daemon_child["env"]["HOME"], ui_child["env"]["HOME"])
        self.assertIn("gpu-tunerd", " ".join(daemon_child["command"]))
        self.assertTrue(any("gpu-tuner" in arg for arg in ui_child["command"]))
        self.assertIn(str(runtime_config / "hosts.json"), ui_child["command"])
        persisted = (
            Path(self.data_dir) / "ui/.config/gpu-tuner/browser-sessions.json"
        )
        self.assertTrue(persisted.is_file())

    def test_supervisor_uses_explicit_bind_ip_and_advertises_it(self):
        socket_path = str(Path(self.temp.name) / "control.sock")
        captured = []

        class FakeProcess:
            def __init__(self, pid):
                self.pid = pid
                self.returncode = None

            def poll(self):
                if self.pid == 2:
                    self.returncode = 1
                    return 1
                return None

            def terminate(self):
                self.returncode = 0

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.returncode = -9

        def fake_popen(command, env=None, **kwargs):
            captured.append({"command": list(command), "env": dict(env or {})})
            if len(captured) == 1:
                Path(socket_path).write_text("socket")
            return FakeProcess(len(captured))

        config_path = Path(self.temp.name) / "gpu-tuner.cfg"
        config_path.write_text(
            'PORT="8765"\nPUBLIC_URL=""\nLAN_IP=""\nBIND_IP="10.0.0.9"\n'
        )
        with patch.object(
            unraid_plugin, "resolve_ui_account", return_value=(os.getuid(), os.getgid())
        ), patch.object(
            unraid_plugin, "detect_lan_ip", return_value="192.168.1.20"
        ), patch.object(
            unraid_plugin, "_restore_fans"
        ), patch.object(
            unraid_plugin.subprocess, "Popen", side_effect=fake_popen
        ), patch.object(
            unraid_plugin.time, "sleep"
        ):
            result = unraid_plugin.supervise(
                self.data_dir,
                str(config_path),
                str(ROOT),
                socket_path,
            )

        self.assertEqual(result, 1)
        self.assertEqual(len(captured), 2)
        ui_child = captured[1]
        self.assertEqual(ui_child["env"]["GPU_TUNER_BIND"], "10.0.0.9")
        self.assertEqual(ui_child["env"]["GPU_TUNER_LAN_IP"], "10.0.0.9")
        self.assertNotIn("GPU_TUNER_BIND", captured[0]["env"])

    def test_set_password_command_reads_only_stdin(self):
        env = os.environ.copy()
        env["GPU_TUNER_INITIAL_PASSWORD"] = "Example-Old-Initial-Password-123"
        result = subprocess.run(
            [sys.executable, "-I", str(HELPER), "--data", self.data_dir, "set-password"],
            input=PASSWORD,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(PASSWORD, result.stdout)
        self.assertNotIn(PASSWORD, result.stderr)

        stored = Path(
            self.data_dir, "ui", ".config", "gpu-tuner", "password.hash"
        ).read_text().strip()
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(verify_password(PASSWORD, stored))

    def test_set_password_rejects_invalid_password_without_writing(self):
        result = subprocess.run(
            [sys.executable, "-I", str(HELPER), "--data", self.data_dir, "set-password"],
            input="short",
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("short", result.stdout)
        self.assertFalse(
            Path(self.data_dir, "ui", ".config", "gpu-tuner", "password.hash").exists()
        )

    def test_reset_password_requires_interactive_terminal(self):
        result = subprocess.run(
            [sys.executable, "-I", str(HELPER), "--data", self.data_dir, "reset-password"],
            input="",
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("interactive terminal", result.stderr)


if __name__ == "__main__":
    unittest.main()
