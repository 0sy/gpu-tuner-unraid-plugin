"""Tests for the native Unraid plugin runtime: data, settings, state and passwords."""

import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gpu_tuner.password_auth import verify_password
from gpu_tuner.unraid_plugin import (
    data_paths,
    detect_lan_ip,
    initialize_data,
    load_plugin_settings,
    main,
    parse_ini_text,
    prepare_ui_runtime,
    resolve_bind_addresses,
    resolve_ui_account,
    set_password,
    sync_browser_sessions_to_flash,
    validate_existing_state,
    validate_password_file,
    validate_public_url,
)


VALID_STATE = {
    "version": 1,
    "gpus": {
        "GPU-TEST-ONLY": {
            "power_w": 130,
            "clock_cap_mhz": None,
            "fan": {
                "mode": "auto",
                "curve": [[40, 40], [80, 100]],
                "manual_pct": 60,
            },
        }
    },
}
PASSWORD = "Example-Strong-Password-123"


class StateValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = Path(self.temp.name) / "data"
        paths = data_paths(str(self.data_dir))
        Path(paths["state"]).mkdir(parents=True)
        self.path = Path(paths["daemon_state"])

    def validate(self, data):
        self.path.write_text(json.dumps(data))
        validate_existing_state(str(self.data_dir))

    def test_valid_state(self):
        self.validate(VALID_STATE)

    def test_missing_state_is_allowed(self):
        self.path.unlink(missing_ok=True)
        validate_existing_state(str(self.data_dir))

    def test_invalid_top_level_structure(self):
        with self.assertRaises(RuntimeError):
            self.validate({"version": 1, "gpus": []})

    def test_invalid_version(self):
        with self.assertRaises(RuntimeError):
            self.validate({"version": 2, "gpus": {}})

    def test_invalid_gpu_power(self):
        invalid = json.loads(json.dumps(VALID_STATE))
        invalid["gpus"]["GPU-TEST-ONLY"]["power_w"] = -10
        with self.assertRaises(RuntimeError):
            self.validate(invalid)

    def test_invalid_clock_cap(self):
        invalid = json.loads(json.dumps(VALID_STATE))
        invalid["gpus"]["GPU-TEST-ONLY"]["clock_cap_mhz"] = 0
        with self.assertRaises(RuntimeError):
            self.validate(invalid)

    def test_invalid_fan_mode(self):
        invalid = json.loads(json.dumps(VALID_STATE))
        invalid["gpus"]["GPU-TEST-ONLY"]["fan"]["mode"] = "unsafe"
        with self.assertRaises(RuntimeError):
            self.validate(invalid)

    def test_invalid_curve_point(self):
        invalid = json.loads(json.dumps(VALID_STATE))
        invalid["gpus"]["GPU-TEST-ONLY"]["fan"]["curve"] = [[40, "fast"]]
        with self.assertRaises(RuntimeError):
            self.validate(invalid)

    def test_invalid_manual_pct(self):
        invalid = json.loads(json.dumps(VALID_STATE))
        invalid["gpus"]["GPU-TEST-ONLY"]["fan"]["manual_pct"] = 101
        with self.assertRaises(RuntimeError):
            self.validate(invalid)


class DataInitializationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = str(Path(self.temp.name) / "data")

    def test_refuses_symlinked_data_directory(self):
        root = Path(self.temp.name) / "data"
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        root.mkdir()
        (root / "ui").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(RuntimeError):
            initialize_data(self.data_dir, os.getuid(), os.getgid())
        self.assertFalse((outside / ".config").exists())

    def test_initializes_directories_and_config(self):
        paths = initialize_data(self.data_dir, os.getuid(), os.getgid())
        for key in ("root", "config", "state", "ui", "credential_dir"):
            self.assertTrue(Path(paths[key]).is_dir(), key)
        config = json.loads(Path(paths["daemon_config"]).read_text())
        self.assertEqual(config["allowed_uid"], os.getuid())
        self.assertIsNone(config["gpu_budget_w"])
        self.assertEqual(config["interval_s"], 2.0)

    def test_preserves_existing_config_and_syncs_allowed_uid(self):
        paths = initialize_data(self.data_dir, 1001, 1001)
        config_path = Path(paths["daemon_config"])
        config = json.loads(config_path.read_text())
        config["gpu_budget_w"] = 450
        config_path.write_text(json.dumps(config))
        Path(paths["daemon_state"]).write_text(json.dumps(VALID_STATE))

        paths = initialize_data(self.data_dir, 1002, 1002)
        updated = json.loads(Path(paths["daemon_config"]).read_text())
        self.assertEqual(updated["allowed_uid"], 1002)
        self.assertEqual(updated["gpu_budget_w"], 450)
        self.assertEqual(
            json.loads(Path(paths["daemon_state"]).read_text()), VALID_STATE
        )


class RuntimeUIHomeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = str(Path(self.temp.name) / "data")
        self.paths = initialize_data(self.data_dir, os.getuid(), os.getgid())
        self.run_dir = str(Path(self.temp.name) / "run")

    def test_prepare_copies_persistent_files_into_runtime_home(self):
        credential = Path(self.paths["credential_dir"])
        (credential / "password.hash").write_text("hash-value\n")
        (credential / "hosts.json").write_text('{"hosts": []}')
        (credential / "browser-sessions.json").write_text('[["a","b"]]')
        (credential / "ssh").mkdir()
        (credential / "ssh" / "id_ed25519").write_text("private-key")

        home, config = prepare_ui_runtime(
            self.paths, self.run_dir, os.getuid(), os.getgid()
        )

        self.assertEqual(home, os.path.join(self.run_dir, "ui"))
        self.assertEqual(
            config,
            os.path.join(self.run_dir, "ui", ".config", "gpu-tuner"),
        )
        self.assertFalse(home.startswith(self.data_dir))
        for name, expected in (
            ("password.hash", "hash-value\n"),
            ("hosts.json", '{"hosts": []}'),
            ("browser-sessions.json", '[["a","b"]]'),
        ):
            path = Path(config, name)
            self.assertEqual(path.read_text(), expected)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(
            Path(config, "ssh", "id_ed25519").read_text(), "private-key"
        )
        self.assertEqual(stat.S_IMODE(Path(home).stat().st_mode), 0o700)

    def test_prepare_removes_stale_runtime_state(self):
        home, _config = prepare_ui_runtime(
            self.paths, self.run_dir, os.getuid(), os.getgid()
        )
        stale = Path(home, "stale")
        stale.write_text("old")
        prepare_ui_runtime(self.paths, self.run_dir, os.getuid(), os.getgid())
        self.assertFalse(stale.exists())

    def test_browser_sessions_are_persisted_to_flash(self):
        _home, config = prepare_ui_runtime(
            self.paths, self.run_dir, os.getuid(), os.getgid()
        )
        runtime_file = Path(config, "browser-sessions.json")
        encoded = '[["' + "a" * 64 + '","' + "b" * 64 + '"]]'
        runtime_file.write_text(encoded)

        result = sync_browser_sessions_to_flash(config, self.paths, None)

        self.assertEqual(result, encoded.encode())
        flash_file = Path(self.paths["credential_dir"], "browser-sessions.json")
        self.assertEqual(flash_file.read_text(), encoded)
        self.assertEqual(stat.S_IMODE(flash_file.stat().st_mode), 0o600)

    def test_set_password_updates_running_runtime_credential(self):
        home, config = prepare_ui_runtime(
            self.paths, self.run_dir, os.getuid(), os.getgid()
        )
        with patch.dict(os.environ, {"GPU_TUNER_UI_HOME": home}):
            set_password(self.data_dir, PASSWORD, os.getuid(), os.getgid())
        flash_hash = Path(self.paths["password"]).read_text()
        runtime_hash = Path(config, "password.hash").read_text()
        self.assertEqual(runtime_hash, flash_hash)


class PluginSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg = Path(self.temp.name) / "gpu-tuner.cfg"

    def test_parse_ini_text(self):
        values = parse_ini_text(
            '# comment\nPORT="08765"\nPUBLIC_URL=\nLAN_IP="192.168.1.5"\n'
            'ignored-key="x"\nnot-a-line\n'
        )
        self.assertEqual(values["PORT"], "08765")
        self.assertEqual(values["PUBLIC_URL"], "")
        self.assertEqual(values["LAN_IP"], "192.168.1.5")
        self.assertNotIn("ignored-key", values)

    def test_defaults_when_file_missing(self):
        self.assertEqual(
            load_plugin_settings(str(self.cfg)),
            {"PORT": "8765", "PUBLIC_URL": "", "LAN_IP": "", "BIND_IP": ""},
        )

    def test_valid_settings_are_canonicalized(self):
        self.cfg.write_text(
            'PORT="08765"\n'
            'PUBLIC_URL="https://gpu-tuner.example.com"\n'
            'LAN_IP="192.168.1.20"\n'
            'BIND_IP="10.0.0.8"\n'
        )
        self.assertEqual(
            load_plugin_settings(str(self.cfg)),
            {
                "PORT": "8765",
                "PUBLIC_URL": "https://gpu-tuner.example.com",
                "LAN_IP": "192.168.1.20",
                "BIND_IP": "10.0.0.8",
            },
        )

    def test_symlinked_settings_file_rejected(self):
        target = Path(self.temp.name) / "outside.cfg"
        target.write_text('PORT="8765"\n')
        self.cfg.symlink_to(target)
        with self.assertRaises(RuntimeError):
            load_plugin_settings(str(self.cfg))

    def test_invalid_port_rejected(self):
        for value in ("80", "70000", "abc", "123456", ""):
            with self.subTest(value=value):
                self.cfg.write_text(f'PORT="{value}"\n')
                with self.assertRaises(RuntimeError):
                    load_plugin_settings(str(self.cfg))

    def test_invalid_public_url_rejected(self):
        for value in (
            "ftp://example.com",
            "http://example.com/path",
            "http://user:pass@example.com",
            "http://example.com/?q=1",
        ):
            with self.subTest(value=value):
                self.cfg.write_text(f'PORT="8765"\nPUBLIC_URL="{value}"\n')
                with self.assertRaises(RuntimeError):
                    load_plugin_settings(str(self.cfg))

    def test_invalid_lan_ip_rejected(self):
        for value in (
            "not-an-ip",
            "999.1.1.1",
            "2001:db8::1",
            "0.0.0.42",
            "0.0.0.0",
            "127.0.0.1",
            "169.254.1.10",
            "224.0.0.1",
            "255.255.255.255",
        ):
            with self.subTest(value=value):
                self.cfg.write_text(f'PORT="8765"\nLAN_IP="{value}"\n')
                with self.assertRaises(RuntimeError):
                    load_plugin_settings(str(self.cfg))

    def test_bind_ip_settings_validation(self):
        for value in ("", "0.0.0.0", "127.0.0.1", "192.168.1.30"):
            with self.subTest(value=value):
                self.cfg.write_text(f'PORT="8765"\nBIND_IP="{value}"\n')
                self.assertEqual(
                    load_plugin_settings(str(self.cfg))["BIND_IP"], value
                )
        for value in (
            "not-an-ip",
            "999.1.1.1",
            "2001:db8::1",
            "0.0.0.42",
            "127.0.0.2",
            "169.254.1.10",
            "224.0.0.1",
            "255.255.255.255",
        ):
            with self.subTest(value=value):
                self.cfg.write_text(f'PORT="8765"\nBIND_IP="{value}"\n')
                with self.assertRaises(RuntimeError):
                    load_plugin_settings(str(self.cfg))

    def test_resolve_bind_addresses_defaults_to_host_ip(self):
        settings = {"BIND_IP": ""}
        self.assertEqual(
            resolve_bind_addresses(settings, "192.168.1.50"),
            ("192.168.1.50", "192.168.1.50"),
        )
        self.assertEqual(
            resolve_bind_addresses(settings, ""),
            ("127.0.0.1", ""),
        )

    def test_resolve_bind_addresses_explicit_overrides(self):
        self.assertEqual(
            resolve_bind_addresses({"BIND_IP": "10.0.0.9"}, "192.168.1.50"),
            ("10.0.0.9", "10.0.0.9"),
        )
        self.assertEqual(
            resolve_bind_addresses({"BIND_IP": "0.0.0.0"}, "192.168.1.50"),
            ("0.0.0.0", "192.168.1.50"),
        )
        self.assertEqual(
            resolve_bind_addresses({"BIND_IP": "127.0.0.1"}, "192.168.1.50"),
            ("127.0.0.1", "192.168.1.50"),
        )

    def test_validate_public_url(self):
        self.assertEqual(validate_public_url(""), "")
        self.assertEqual(
            validate_public_url("http://192.168.1.10:18765"),
            "http://192.168.1.10:18765",
        )
        with self.assertRaises(ValueError):
            validate_public_url("http://192.168.1.10:18765/extra")

    def test_detect_lan_ip_uses_configured_address(self):
        self.assertEqual(detect_lan_ip("192.168.1.50"), "192.168.1.50")

    def test_detect_lan_ip_rejects_unusable_configured_address(self):
        for value in ("0.0.0.42", "0.0.0.0", "127.0.0.1", "169.254.1.10", "224.0.0.1"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    detect_lan_ip(value)

    def test_detect_lan_ip_ignores_unusable_and_prefers_route_source(self):
        def fake_run(command, *args, **kwargs):
            if command[:3] == ["ip", "-4", "route"]:
                return SimpleNamespace(
                    stdout="1.1.1.1 via 10.0.0.1 dev eth0 src 10.0.0.8 uid 0\n"
                )
            if command[:3] == ["ip", "-4", "-o"]:
                return SimpleNamespace(
                    stdout="2: eth0    inet 172.17.0.1/16 scope global docker0\n"
                )
            if command[:1] == ["hostname"]:
                return SimpleNamespace(stdout="0.0.0.42\n")
            return SimpleNamespace(stdout="")

        with patch(
            "gpu_tuner.unraid_plugin.subprocess.run", side_effect=fake_run
        ), patch(
            "gpu_tuner.unraid_plugin.socket.getaddrinfo",
            return_value=[(None, None, None, None, ("0.0.0.42", 0))],
        ):
            self.assertEqual(detect_lan_ip(), "10.0.0.8")

    def test_detect_lan_ip_falls_back_to_global_interface_address(self):
        def fake_run(command, *args, **kwargs):
            if command[:3] == ["ip", "-4", "route"]:
                return SimpleNamespace(stdout="")
            if command[:3] == ["ip", "-4", "-o"]:
                return SimpleNamespace(
                    stdout=(
                        "1: lo    inet 127.0.0.1/8 scope host lo\n"
                        "2: eth0    inet 192.168.1.25/24 brd 192.168.1.255 scope global eth0\n"
                    )
                )
            if command[:1] == ["hostname"]:
                return SimpleNamespace(stdout="0.0.0.42\n")
            return SimpleNamespace(stdout="")

        with patch(
            "gpu_tuner.unraid_plugin.subprocess.run", side_effect=fake_run
        ), patch(
            "gpu_tuner.unraid_plugin.socket.getaddrinfo",
            return_value=[(None, None, None, None, ("0.0.0.42", 0))],
        ):
            self.assertEqual(detect_lan_ip(), "192.168.1.25")

    def test_detect_lan_ip_returns_empty_when_only_unusable_addresses_exist(self):
        def fake_run(command, *args, **kwargs):
            if command[:1] == ["hostname"]:
                return SimpleNamespace(
                    stdout="0.0.0.42 127.0.0.1 169.254.1.10 224.0.0.1\n"
                )
            return SimpleNamespace(stdout="")

        with patch(
            "gpu_tuner.unraid_plugin.subprocess.run", side_effect=fake_run
        ), patch(
            "gpu_tuner.unraid_plugin.socket.getaddrinfo",
            return_value=[(None, None, None, None, ("0.0.0.42", 0))],
        ):
            self.assertEqual(detect_lan_ip(), "")


class ServiceAccountTests(unittest.TestCase):
    def test_root_fails_closed_when_service_account_missing(self):
        with patch("pwd.getpwnam", side_effect=KeyError), patch(
            "gpu_tuner.unraid_plugin.os.geteuid", return_value=0
        ):
            with self.assertRaises(RuntimeError):
                resolve_ui_account("gpu-tuner")


class PasswordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = str(Path(self.temp.name) / "data")
        self.paths = initialize_data(self.data_dir, os.getuid(), os.getgid())
        self.hash_path = Path(self.paths["password"])

    def test_missing_password_file(self):
        self.assertFalse(validate_password_file(self.data_dir))

    def test_set_password_hashes_without_plaintext(self):
        set_password(self.data_dir, PASSWORD, os.getuid(), os.getgid())
        self.assertTrue(validate_password_file(self.data_dir))
        stored = self.hash_path.read_text().strip()
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(verify_password(PASSWORD, stored))
        self.assertFalse(verify_password("Wrong-Password-123", stored))
        self.assertEqual(stat.S_IMODE(self.hash_path.stat().st_mode), 0o600)

    def test_invalid_password_does_not_replace_existing_hash(self):
        set_password(self.data_dir, PASSWORD, os.getuid(), os.getgid())
        original = self.hash_path.read_text()
        for value in ("short", "has\x00nul" + "x" * 20):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    set_password(self.data_dir, value, os.getuid(), os.getgid())
                self.assertEqual(self.hash_path.read_text(), original)

    def test_invalid_stored_hash_rejected(self):
        self.hash_path.write_text("not-a-hash\n")
        with self.assertRaises(RuntimeError):
            validate_password_file(self.data_dir)

    def test_symlink_password_file_rejected(self):
        target = Path(self.temp.name) / "outside"
        target.write_text("x")
        self.hash_path.symlink_to(target)
        with self.assertRaises(RuntimeError):
            validate_password_file(self.data_dir)

    def test_symlink_state_file_rejected(self):
        state_path = Path(self.temp.name) / "data/state/state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        target = Path(self.temp.name) / "outside.json"
        target.write_text(json.dumps(VALID_STATE))
        state_path.symlink_to(target)
        with self.assertRaises(RuntimeError):
            validate_existing_state(self.data_dir)


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = str(Path(self.temp.name) / "data")

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--data", self.data_dir, *args])
        return code, out.getvalue(), err.getvalue()

    def test_init_and_validate_state(self):
        code, out, _ = self.run_cli("init")
        self.assertEqual(code, 0)
        self.assertIn("initialized", out)
        code, _, _ = self.run_cli("validate-state")
        self.assertEqual(code, 0)
        Path(data_paths(self.data_dir)["daemon_state"]).write_text("{bad")
        code, _, err = self.run_cli("validate-state")
        self.assertEqual(code, 1)
        self.assertIn("gpu-tuner-unraid:", err)

    def test_validate_url_command(self):
        code, _, _ = self.run_cli("validate-url", "http://192.168.1.10:8765")
        self.assertEqual(code, 0)
        code, _, err = self.run_cli("validate-url", "http://example.com/path")
        self.assertEqual(code, 1)
        self.assertIn("Invalid GPU_TUNER_PUBLIC_URL", err)

    def test_validate_url_reads_stdin(self):
        with patch("sys.stdin", io.StringIO("https://gpu-tuner.example.com\n")):
            code, _, _ = self.run_cli("validate-url")
        self.assertEqual(code, 0)

    def test_supervise_accepts_config_after_subcommand(self):
        config = str(Path(self.temp.name) / "gpu-tuner.cfg")
        socket_path = str(Path(self.temp.name) / "control.sock")
        with patch("gpu_tuner.unraid_plugin.supervise", return_value=0) as supervise:
            code, _, err = self.run_cli(
                "supervise",
                "--config", config,
                "--lib", self.temp.name,
                "--socket", socket_path,
            )
        self.assertEqual(code, 0, err)
        supervise.assert_called_once_with(
            self.data_dir, config, self.temp.name, socket_path, "gpu-tuner"
        )

    def test_detect_ip_command(self):
        code, out, _ = self.run_cli("detect-ip")
        self.assertEqual(code, 0)
        self.assertIsInstance(out, str)


if __name__ == "__main__":
    unittest.main()
