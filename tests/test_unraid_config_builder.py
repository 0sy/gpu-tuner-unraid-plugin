"""Plugin-specific config-builder metadata and example packaging."""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpu_tuner import configcheck, hosts
from gpu_tuner.server import config_json
from gpu_tuner.unraid_plugin import initialize_data


class FakeHub:
    def __init__(self):
        self.hosts = hosts.default_hosts()


class ConfigBuilderPluginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = os.path.join(self.temp.name, "data")
        self.paths = initialize_data(self.data_dir, os.getuid(), os.getgid())

    def test_uses_persistent_plugin_paths_and_commands(self):
        env = {
            "GPU_TUNER_HOSTS_DISPLAY_PATH": self.paths["credential_dir"] + "/hosts.json",
            "GPU_TUNER_CONFIG_DISPLAY_PATH": self.paths["daemon_config"],
            "GPU_TUNER_UI_RESTART_CMD": "/etc/rc.d/rc.gpu-tuner restart",
            "GPU_TUNER_DAEMON_RESTART_CMD": "/etc/rc.d/rc.gpu-tuner restart",
            "GPU_TUNER_DAEMON_LOG_CMD": "tail -n 5 /var/log/gpu-tuner.log",
            "GPU_TUNER_HOSTS_CHECK_CMD": "",
            "GPU_TUNER_CONFIG_USE_SUDO": "0",
            "GPU_TUNER_CONFIG_DIR_MODE": "700",
        }
        with patch.dict(os.environ, env, clear=False):
            doc = config_json(FakeHub(), demo=False, hosts_from_file=False, hosts_path="/run/gpu-tuner/ui/.config/gpu-tuner/hosts.json")
        self.assertEqual(doc["hosts"]["path"], env["GPU_TUNER_HOSTS_DISPLAY_PATH"])
        self.assertEqual(doc["config"]["path"], env["GPU_TUNER_CONFIG_DISPLAY_PATH"])
        self.assertEqual(doc["hosts"]["restart"], "/etc/rc.d/rc.gpu-tuner restart")
        self.assertEqual(doc["hosts"]["check"], "")
        self.assertEqual(doc["config"]["restart"], "/etc/rc.d/rc.gpu-tuner restart")
        self.assertEqual(doc["config"]["log"], "tail -n 5 /var/log/gpu-tuner.log")
        self.assertFalse(doc["config"]["sudo"])
        self.assertEqual(doc["config"]["dir_mode"], "700")
        self.assertEqual(doc["config"]["template"]["allowed_uid"], os.getuid())

    def test_installed_example_is_present_and_valid(self):
        example = configcheck.EXAMPLE
        self.assertTrue(Path(example).is_file(), example)
        self.assertIsNotNone(configcheck.example_doc())
        self.assertTrue(stat.S_ISREG(Path(example).stat().st_mode))


if __name__ == "__main__":
    unittest.main()
