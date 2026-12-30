# Unraid plugin release candidate

Candidate version: `1.4.0-unraid.1-beta.1`, based on upstream GPU Tuner 1.4.0.

This is a separate native Unraid plugin project; the Docker container version remains in
`0sy/gpu-tuner-unraid` for existing Community Applications users. The plugin installs code
directly on Unraid and manages the root daemon and unprivileged WebUI through
`/etc/rc.d/rc.gpu-tuner`. It preserves upstream GPU Tuner behavior and the Unraid
security features: password login, remembered sessions, password reset, Host/Origin checks,
safe fan restoration on stop/shutdown, persistent flash state and validation of settings.

## Prepared artifacts

- `gpu-tuner.plg`: native plugin definition. Downloads and caches the versioned GitHub source
  archive at `/boot/config/plugins/gpu-tuner/source-<version>.tar.gz`, runs
  `plugin/scripts/install.sh` on install/boot, and removes plugin files through the installed
  `remove.sh` (with an inline fallback) on uninstall.
- `plugin/scripts/install.sh`: installs code to `/usr/local/lib/gpu-tuner/`, the WebUI page to
  `/usr/local/emhttp/plugins/gpu-tuner/`, the service script, reset helper and shutdown hook;
  preserves persistent settings and state on flash and gives the unprivileged WebUI a
  writable runtime HOME under `/run/gpu-tuner/ui` because the FAT flash mount is not
  traversable by the service account.
- LAN IP detection ignores unusable IPv4 addresses (including `0.0.0.0/8`) and prefers the
  default-route source; settings validation rejects unusable `LAN_IP` values.
- The WebUI binds the host's detected LAN IP by default. `BIND_IP` lets users choose a
  different local IP, `0.0.0.0`, or `127.0.0.1`; if detection fails it falls back to
  `127.0.0.1`, not `0.0.0.0`.
- The WebUI runs as a dedicated `gpu-tuner` service account, with sanitized child environments,
  isolated Python mode, plugin-mode desktop-auth disabled, per-client login throttling, bounded
  HTTP connections/request deadlines, and hardened token/log handling.
- Settings validation rejects alternate `#file`/`#command` targets and attacker-supplied
  `#defaults`/`#defaultfile`; data paths reject symlinks and daemon writes use atomic unique
  temp files. The service PID is verified against `/proc/<pid>/cmdline` and forced stops clean
  up tracked children.
- The plugin source archive is pinned to the immutable release tag, must be a regular bounded
  file, and archive members are validated before extraction.
- Upstream GPU Tuner 1.4.0 is merged: Help panel, (i) pop-up explanations, read-only config
  builder (`/api/config`, `/api/validate-config`), stricter daemon config bounds, and upstream
  HTTP/body/file-reading hardening. The config builder and help text use the plugin's persistent
  flash paths and `/etc/rc.d/rc.gpu-tuner` service control.
- The settings page shows a prominent Open WebUI link at the top using the live listen IP
  and current port, falling back to `PUBLIC_URL`.
- The native plugin runs directly on the host network; no Docker bridge network or port
  publishing is involved.
- `plugin/scripts/remove.sh`: removes installed files and cached archives while keeping
  `/boot/config/plugins/gpu-tuner/` for a later reinstall.
- `plugin/emhttp/plugins/gpu-tuner/GPUTuner.page`, `include/update.php`, `include/exec.php`,
  `scripts/apply`: settings page with service status/start/stop/restart, validated settings,
  password setting and log viewing.
- `gpu_tuner/unraid_plugin.py` and `gpu-tuner-unraid`: native supervisor, data initialization,
  settings/password CLI helpers and validation.
- `plugin/rc.d/rc.gpu-tuner`, `plugin/sbin/gpu-tuner-reset-password`, `event/started` and
  `event/stopping_svcs`: service control, terminal recovery command and Unraid lifecycle hooks.
- `icon.svg`: vector source; `icon.png`: transparent 256-pixel Unraid icon installed by the
  plugin for the page and plugin manager.
- `pynvml.py`: vendored `nvidia-ml-py` module so the system Python works on Unraid without pip.
- `.github/workflows/tests.yml`: native Python/plugin tests, PHP include/endpoint tests, shell
  syntax checks, plugin asset validation and offline upstream checks. No Docker build is
  required.
- `docs/unraid.md`: native installation, settings, networking, password recovery, persistent
  data and troubleshooting.

## Publication steps

1. Push this repository (`0sy/gpu-tuner-unraid-plugin`) and its tagged release
   `1.4.0-unraid.1-beta.1`.
2. Verify the public plugin URL and icon with:

   ```bash
   python3 tests/check_unraid_assets.py --public
   ```

3. Install from `https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/gpu-tuner.plg`
   on Unraid and confirm Settings → GPU Tuner, password setup/login/remember/reset, service
   start/stop/restart, settings validation, flash persistence across reboot, and fan restoration
   on shutdown.
4. Update the plugin listing/Community Applications metadata for the native plugin URL.

## Local release checks

Run the native regression suite:

```bash
python3 -m unittest discover -s tests -p 'test_unraid_*.py' -v
python3 tests/check_unraid_assets.py
tests/gpu-tuner-test.sh
bash -n plugin/scripts/install.sh plugin/scripts/remove.sh plugin/rc.d/rc.gpu-tuner \
  plugin/sbin/gpu-tuner-reset-password \
  plugin/emhttp/plugins/gpu-tuner/scripts/apply \
  plugin/emhttp/plugins/gpu-tuner/event/started \
  plugin/emhttp/plugins/gpu-tuner/event/stopping_svcs
php -l plugin/emhttp/plugins/gpu-tuner/include/update.php
php -l plugin/emhttp/plugins/gpu-tuner/include/exec.php
php -l plugin/emhttp/plugins/gpu-tuner/GPUTuner.page
```

The PHP tests require `php` locally; they are skipped when PHP is unavailable. The installer
tests use `GPU_TUNER_INSTALL_ROOT` and do not touch the host filesystem. Before release, repeat
the manual Unraid checks listed above on a test system with the NVIDIA Driver plugin installed.
