# GPU Tuner for Unraid

Native Unraid plugin for monitoring and tuning NVIDIA GPUs: power limits, fan curves and monitoring. It is an Unraid adaptation of [willboyden/gpu-tuner](https://github.com/willboyden/gpu-tuner), maintained in [0sy/gpu-tuner-unraid-plugin](https://github.com/0sy/gpu-tuner-unraid-plugin).

The Docker container version remains available in [0sy/gpu-tuner-unraid](https://github.com/0sy/gpu-tuner-unraid). Do not install or run both versions at the same time; they control the same GPUs and default to port `8765`. The plugin installer stops with a warning if the container is still installed.

**Beta release:** `1.4.0-unraid.1-beta.1` is a native Unraid plugin (no Docker container). Install `https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/gpu-tuner.plg` from **Plugins → Install Plugin**.

Read the [Unraid installation and operation guide](docs/unraid.md) for setup, networking, password recovery, persistent data, updates and rollback.

## What it provides

- Native Unraid plugin with a root `gpu-tunerd` daemon and an unprivileged, password-protected WebUI
- Live GPU monitoring, power limits, fan curves/modes, clock caps and a combined GPU power budget
- **Settings → GPU Tuner** page for service control, live WebUI link, settings, password changes and logs
- Password login, Remember me, session logout, password reset and Host/Origin validation
- Host-IP binding by default, with optional **Listen IP** (`BIND_IP`) and **WebUI URL** settings
- Persistent settings, GPU state, credentials and remembered sessions under `/boot/config/plugins/gpu-tuner/`
- Automatic startup after reboot and safe restoration of NVIDIA driver fan control on shutdown
- GPU Tuner 1.4.0 Help panel, `(i)` pop-up explanations and a read-only Config files builder

## Installation

1. In Unraid, open **Plugins → Install Plugin** and enter the plugin URL above.
2. Open **Settings → GPU Tuner** and set a WebUI password (12–1024 characters).
3. Optional: set **WebUI port**, **WebUI URL**, **Listen IP** and **LAN IP** for your network setup.
4. Open the WebUI at the host URL shown on the settings page and sign in.

Or install from Unraid Terminal:

```bash
plugin install https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/gpu-tuner.plg
```

The plugin installs code under `/usr/local/lib/gpu-tuner/` and the settings page under `/usr/local/emhttp/plugins/gpu-tuner/`; persistent data remains on the flash drive.

## Security

- The WebUI is served over HTTP. Use a trusted LAN or place it behind an HTTPS reverse proxy/VPN before exposing it beyond your local network.
- The unprivileged WebUI runs as the dedicated `gpu-tuner` service account created by the installer on each boot.
- Unraid’s FAT flash drive cannot reliably enforce Unix permissions. Restrict access to the flash share and physical USB device; retained data includes the password hash, remembered-session digests and optional SSH keys.
- Removing the plugin deletes installed files and `/run/gpu-tuner`, but deliberately retains `/boot/config/plugins/gpu-tuner/` for rollback/reinstall. Delete that folder for a clean removal.

## Development and release files

- [docs/unraid.md](docs/unraid.md) — Unraid installation, operation, networking, security notes and troubleshooting
- [docs/release-candidate.md](docs/release-candidate.md) — release checks and artifact notes
- [gpu-tuner.plg](gpu-tuner.plg) — Unraid plugin manifest
- Tests: `python3 -m unittest discover -s tests -p 'test_unraid_*.py'`, `tests/gpu-tuner-test.sh`, `python3 tests/check_unraid_assets.py`

## Support

Report native plugin issues at [0sy/gpu-tuner-unraid-plugin/issues](https://github.com/0sy/gpu-tuner-unraid-plugin/issues). Include the Unraid version, NVIDIA driver version, GPU model, plugin version and relevant logs. Remove passwords, session tokens and credential hashes before sharing files or logs.

## Acknowledgments

GPU Tuner was created by [willboyden](https://github.com/willboyden). The Unraid adaptation is maintained by [0sy](https://github.com/0sy), with assistance from [OpenAI Codex](https://openai.com/codex/) on packaging, WebUI authentication, testing and documentation.
