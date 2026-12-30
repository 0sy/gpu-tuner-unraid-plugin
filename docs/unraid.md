# GPU Tuner on Unraid

GPU Tuner provides NVIDIA GPU monitoring, power limits, fan curves and clock caps through a
password-protected WebUI. On Unraid it is a **native plugin**: there is no Docker image or
container template. The root daemon and an unprivileged WebUI run directly on Unraid, and
settings, saved GPU state and WebUI credentials persist on the flash drive.

This plugin is maintained in [0sy/gpu-tuner-unraid-plugin](https://github.com/0sy/gpu-tuner-unraid-plugin),
based on [willboyden/gpu-tuner](https://github.com/willboyden/gpu-tuner). The separate Docker
container version is maintained in [0sy/gpu-tuner-unraid](https://github.com/0sy/gpu-tuner-unraid).
Do not install or run both versions at the same time; they control the same GPUs and default to
port `8765`.

## Requirements

- Unraid 6.9 or later (the plugin uses the system `/usr/bin/python3`).
- The NVIDIA Driver plugin installed, with a supported GPU visible in `nvidia-smi`.
- A GPU assigned exclusively to a VM is not available to the host plugin.
- An unused host TCP port for the WebUI. The default is `8765`.

Some GPU models support monitoring without exposing fan or clock controls. Use the WebUI only
on a trusted LAN or behind an HTTPS reverse proxy. Run only one GPU controller against the same
cards at a time. Controls in the WebUI change settings on your real GPUs.

## Installation

The plugin installer checks for an existing GPU Tuner Docker container first. If one is present,
installation stops with a warning because the container and native plugin control the same GPUs
and default to port `8765`. Back up `/mnt/user/appdata/gpu-tuner`, stop and remove the container,
disable its autostart, then install the plugin again.

1. In Unraid, open **Plugins → Install Plugin**.
2. Enter the plugin URL:

   ```text
   https://raw.githubusercontent.com/0sy/gpu-tuner-unraid-plugin/main/gpu-tuner.plg
   ```

3. Select **Install**. The plugin manager downloads and caches the versioned source archive at
   `/boot/config/plugins/gpu-tuner/source-<version>.tar.gz`, installs the code under
   `/usr/local/lib/gpu-tuner/`, installs the settings page under
   `/usr/local/emhttp/plugins/gpu-tuner/`, and starts the service.
4. Open **Settings → GPU Tuner**.
5. Set a **WebUI password** of 12–1024 characters. There is no default password. The password
   is stored as a salted hash under `/boot/config/plugins/gpu-tuner/ui/.config/gpu-tuner/`.
6. Check the **WebUI port** (default `8765`). The service listens on the host's detected LAN
   IP by default; optionally set **WebUI URL**, **LAN IP** or **Listen IP**. Select **Apply**.
7. Open `http://<unraid-host>:8765/` in a browser and sign in with the password you set.

After installation, the plugin code is in RAM and is reinstalled automatically on every boot
from the cached archive on flash. Your settings, GPU state and password hash stay on flash and
survive updates and reboots.

To uninstall, use **Plugins → Installed Plugins → GPU Tuner → Remove**. Removal stops the
service, deletes installed program files, cached archives and the `/run/gpu-tuner` runtime
directory, but deliberately leaves `/boot/config/plugins/gpu-tuner/` in place so settings and
saved GPU state are not lost. Retained files include the password hash, remembered-session
digests, `hosts.json` and any SSH private key; delete that directory manually for a clean slate.

## Settings page

**Settings → GPU Tuner** shows service status and controls, settings, password management and
the end of `/var/log/gpu-tuner.log`.

| Setting | Meaning |
| --- | --- |
| `PORT` | TCP port for the WebUI, 1024–65535. Default `8765`. |
| `PUBLIC_URL` | Browser-facing URL, for example `http://192.168.1.10:8765` or `https://gpu-tuner.example.com` behind a reverse proxy. Leave blank for direct local-address access only. |
| `BIND_IP` | Optional IPv4 listen address. Leave blank to bind the host's detected LAN IP (the default). Set a specific local IPv4 to listen only on that address, `0.0.0.0` for all interfaces, or `127.0.0.1` for localhost only. |
| `LAN_IP` | Optional usable IPv4 address for Host/Origin checks and the live Open WebUI link. Leave blank to detect the host's LAN address automatically. An explicit non-loopback `BIND_IP` is advertised instead. |

Values are validated before `/boot/config/plugins/gpu-tuner/gpu-tuner.cfg` is saved. Invalid
entries keep the previous value and are logged. Ports are canonicalized; `LAN_IP` must be a
usable IPv4 address or blank (loopback, `0.0.0.0/8`, link-local, multicast and reserved
addresses are rejected); `BIND_IP` must be blank, a usable IPv4 address, `0.0.0.0` or
`127.0.0.1`; `PUBLIC_URL` must be a valid HTTP or HTTPS origin with no credentials, path
(other than `/`), query or fragment. **Default** restores the plugin defaults.

The **Service** section includes an **Open WebUI** link built from the live listen IP and
current port, so you can open the WebUI directly from the settings page. With the default
blank `BIND_IP`, that is the host's detected LAN IP. If no usable IP is available, it falls
back to `PUBLIC_URL` when one is configured. The link refreshes automatically when the page
checks service status.

The WebUI includes the upstream GPU Tuner 1.4.0 **Help** panel, `(i)` explanatory pop-ups and a
read-only **Config files** builder. The builder can draft and validate `hosts.json` (stored at
`/boot/config/plugins/gpu-tuner/ui/.config/gpu-tuner/hosts.json`) and the daemon
`config.json` (stored at `/boot/config/plugins/gpu-tuner/config/config.json`), then shows the
Unraid commands to install them yourself. It never writes either file from the browser; the
power budget remains controllable through the normal daemon API.

**Apply** restarts the service only if it is already running. If the service is stopped, the
new settings are saved and the service stays stopped until you select **Start**.

The service controls call `/etc/rc.d/rc.gpu-tuner`:

```bash
/etc/rc.d/rc.gpu-tuner start
/etc/rc.d/rc.gpu-tuner stop
/etc/rc.d/rc.gpu-tuner restart
/etc/rc.d/rc.gpu-tuner status
```

The service also starts on the Unraid `started` event and stops on `stopping_svcs` and during
system shutdown so GPU fan control is returned to the driver. Stop waits up to 45 seconds for
the supervisor to restore automatic fan control.

## Networking

GPU Tuner is a native plugin and runs directly on the Unraid host network. There is no Docker
container, bridge network or port mapping to configure. By default the WebUI binds the host's
detected LAN IPv4 address on the configured port. Set **Listen IP** (`BIND_IP`) to bind a
different local IP (for example a custom bridge interface such as `br0`), `0.0.0.0` to listen
on all interfaces, or `127.0.0.1` for localhost only. If the host's IP address changes, restart
the service so it binds the new address, or set an explicit `BIND_IP`. If no usable host IP can
be detected and `BIND_IP` is blank, the service fails closed by binding `127.0.0.1` instead of
exposing every interface; set `LAN_IP` or `BIND_IP` explicitly to enable remote access.

The WebUI remains protected by the password login, Host checks and Origin checks. The Host and
Origin of a browser request must match one of:

- `127.0.0.1:<port>` or `localhost:<port>` (for local access),
- the configured or detected `LAN_IP:<port>` (or an explicit non-loopback `BIND_IP:<port>`),
- the host and scheme from `PUBLIC_URL`.

For direct access, set **WebUI URL** to the address used in your browser. If you change the
port, update **WebUI URL** to match. Behind a reverse proxy, set **WebUI URL** to the public
URL and point the proxy at the Unraid host and configured WebUI port.

Automatic `LAN_IP` detection prefers the source address of the default IPv4 route, then global
interface addresses and hostname lookups. It ignores unusable values such as `0.0.0.0/8`, which
some Unraid hosts report for their hostname. If you still see an unexpected detected IP in
`/var/log/gpu-tuner.log`, set **LAN IP** (`BIND_IP` if you also want to change the listen
address) or **WebUI URL** explicitly in **Settings → GPU Tuner** and apply.

HTTP and HTTPS URLs with IP addresses or DNS names are supported. Credentials, paths beyond
`/`, queries and fragments are rejected. If `PUBLIC_URL` uses HTTPS, cookies for that public
host receive the `Secure` flag. Forwarded headers do not expand the allowed hosts or origins.

### Security notes

- The WebUI serves plain HTTP on its listen address. The password and session cookie are not
  encrypted in transit unless traffic goes through an HTTPS reverse proxy or VPN. Use the
  built-in **WebUI URL** setting with an HTTPS reverse proxy before exposing access beyond a
  trusted LAN, or bind `127.0.0.1` for localhost-only access.
- The WebUI runs as a dedicated unprivileged `gpu-tuner` account created by the plugin
  installer on each boot. The root control daemon only accepts connections from root and that
  dedicated account. Plugin mode disables the desktop nonce/token sign-in path and accepts only
  password-authenticated browser sessions.
- The Unraid flash drive is FAT and cannot reliably enforce Unix file permissions. Anyone who
  can read or modify `/boot/config/plugins/gpu-tuner/` or the flash share can read the password
  hash, remembered-session digests, `hosts.json` and optional SSH private keys, or alter plugin
  files. Restrict access to the Unraid flash share and physical USB device accordingly.

### Reverse proxy (Nginx Proxy Manager)

Set **WebUI URL** to the public browser URL, for example
`https://gpu-tuner.example.com`. Configure Nginx Proxy Manager to terminate TLS and forward
HTTP to the Unraid host's configured WebUI port (`8765` by default). Preserve the browser's
`Host` and `Origin` headers. The plugin continues serving HTTP internally and needs no
certificate of its own.

When using Unraid's WebUI launch shortcut, point it at the same public URL. The `PUBLIC_URL`
setting controls application validation; the shortcut only controls the address Unraid opens.

## Sign-in and Remember me

Select **Remember me** to stay signed in until logout or password change. Remembered sessions
are stored as token digests under `/boot/config/plugins/gpu-tuner/ui/.config/gpu-tuner/` and
survive service restarts and plugin updates when flash data is retained. Without Remember me,
sessions expire after 12 hours and are lost when the service restarts.

The cookie contains a random session token, never your password. Up to 32 browser sessions are
retained; additional sign-ins evict the oldest session. Browsers limit cookie lifetimes: GPU
Tuner sets a 400-day cookie and renews it during authenticated use. Clearing browser data,
privacy settings, or leaving the app unused beyond the browser's cookie lifetime may require
signing in again.

Use **Log out** to revoke the current browser session and return to the login page. Changing the
WebUI password invalidates existing browser sessions; the separate desktop token is preserved.

## Set or reset the WebUI password

From **Settings → GPU Tuner**, enter the new password in both password fields and select
**Set password**. The password is sent only in that same-origin request body and is passed to
the plugin helper on stdin — never in command-line arguments, environment variables or logs.
The helper stores only a salted password hash: scrypt when Python's `hashlib` supports it,
otherwise PBKDF2-HMAC-SHA256 (Unraid's Python build may lack `hashlib.scrypt`). No service
restart is needed. On success, existing
browser sessions must sign in again with the new password.

From Unraid **Terminal**, the password can also be reset interactively:

```bash
gpu-tuner-reset-password
```

The command prompts for the new password twice with hidden input. The current password is not
required; administrator access to the Unraid terminal authorizes recovery. A confirmation
mismatch or invalid password leaves the existing password unchanged. Existing browser sessions
are rejected on their next authenticated request. GPU settings and the separate desktop token
are preserved.

The login page's **Forgot password?** section shows the same `gpu-tuner-reset-password`
command.

### Recovery when the page or service cannot start

- **No password is set:** the settings page shows a warning; set a password there, or run
  `gpu-tuner-reset-password` in Terminal. You can also remove only
  `/boot/config/plugins/gpu-tuner/ui/.config/gpu-tuner/password.hash` and set a new password;
  the existing password is never replaced automatically by an environment variable.
- **Invalid or damaged password hash:** back up the plugin data directory, remove
  `ui/.config/gpu-tuner/password.hash`, then set a new password from the settings page or with
  `gpu-tuner-reset-password`.
- **Service refuses to start because of state:** the supervisor validates
  `/boot/config/plugins/gpu-tuner/state/state.json` before starting. Back up the file and
  inspect `/var/log/gpu-tuner.log`. If the file is corrupt, stop the service, restore a good
  backup or remove the corrupt state file to start from an empty saved state, then start the
  service again.
- **Settings rejected at startup:** inspect `/boot/config/plugins/gpu-tuner/gpu-tuner.cfg`;
  it must contain only valid `PORT`, `PUBLIC_URL`, `LAN_IP` and `BIND_IP` values. Correct
  invalid values from **Settings → GPU Tuner** or restore a backup.

## Persistent data

All plugin data is under `/boot/config/plugins/gpu-tuner/` on the Unraid flash drive. Code is
installed outside this directory in RAM and is recreated on boot.

The unprivileged WebUI cannot traverse Unraid's FAT flash mount, so the supervisor runs it with a
private HOME at `/run/gpu-tuner/ui`. On start it mirrors `password.hash`, `hosts.json`, `ssh/`
and `browser-sessions.json` from flash into that runtime directory; remembered-session changes
are written back to flash by the root supervisor. Session tokens and sign-in nonces are
ephemeral in the runtime directory.

| Path | Purpose |
| --- | --- |
| `gpu-tuner.cfg` | Settings: `PORT`, `PUBLIC_URL`, `LAN_IP`, `BIND_IP` |
| `config/config.json` | Daemon configuration, allowed WebUI uid and combined GPU power budget |
| `state/state.json` | Saved GPU settings: power limits, fan curves/modes, clock caps |
| `ui/.config/gpu-tuner/password.hash` | WebUI password hash |
| `ui/.config/gpu-tuner/browser-sessions.json` | Remembered browser session token digests |
| `ui/.config/gpu-tuner/hosts.json` | Optional remote-machine configuration |
| `ui/.config/gpu-tuner/ssh/` | Optional SSH key for remote machines |
| `source-<version>.tar.gz` | Cached source archive used by the plugin manager on boot |

Keep this directory when updating. Do not share it between running systems or publish
credential files in support requests. The flash drive is FAT, so file permissions are best
effort on flash; the plugin still creates and validates its own directories and files, and the
WebUI runs as the dedicated unprivileged `gpu-tuner` account (created by the plugin installer
on each boot) from its `/run/gpu-tuner/ui` runtime HOME.

## Updates and backups

Back up `/boot/config/plugins/gpu-tuner/` before updating. In Unraid, use **Plugins → Check for
Updates** or install the current `gpu-tuner.plg` again. The plugin manager downloads the new
versioned archive, runs the installer, preserves your settings/state/credentials, and restarts
the service if it was running. Remembered sessions remain valid unless the password changed;
ordinary sessions require signing in again after the restart.

To roll back, stop the service, reinstall the previous plugin version with the plugin manager
(or restore a previous `.plg`/archive backup), and restore the matching data directory backup if
needed. The cached archives are named by version, so keep the desired version if you plan to
reinstall offline.

## Troubleshooting and support

- **HTTP 421 or 403:** ensure `PUBLIC_URL` matches the browser scheme, hostname and non-default
  port, or set `LAN_IP` to the address used. For reverse proxies, preserve `Host` and `Origin`.
- **Service is stopped or will not start:** check **Settings → GPU Tuner** status and refresh
  the log, or run `/etc/rc.d/rc.gpu-tuner status` and read `/var/log/gpu-tuner.log`. If the
  log says `cannot listen on <ip>:<port>`, the configured `BIND_IP` is not assigned to the
  host; clear it to use the detected host IP, choose a local address, or use `0.0.0.0`.
- **Password authentication unavailable:** the stored hash is missing or invalid. Set a
  password from the settings page or run `gpu-tuner-reset-password`.
- **GPU not detected:** check the NVIDIA Driver plugin, `nvidia-smi`, and that the GPU is not
  assigned exclusively to a running VM. The plugin does not need Docker.
- **Controls unavailable:** some GPU models expose monitoring only. Check the capabilities
  reported in the WebUI.
- **Icon or page missing:** run the plugin installer again from **Plugins → Install Plugin**;
  the page and icons are installed under `/usr/local/emhttp/plugins/gpu-tuner/`.
- **Log path:** `/var/log/gpu-tuner.log`. Settings validation warnings are also written through
  Unraid's `write_log()` to the system log.

Report native plugin issues at [0sy/gpu-tuner-unraid-plugin/issues](https://github.com/0sy/gpu-tuner-unraid-plugin/issues).
Include the Unraid version, NVIDIA driver version, GPU model, plugin version and relevant logs.
Remove passwords, session tokens and credential hashes before sharing files or logs.
