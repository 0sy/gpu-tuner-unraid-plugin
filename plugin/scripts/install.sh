#!/bin/bash
# Install the GPU Tuner Unraid plugin files from an extracted repository archive.
# Called by gpu-tuner.plg on every boot/install and on updates.
set -euo pipefail

VERSION="${1:-unknown}"
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
ROOT="${GPU_TUNER_INSTALL_ROOT:-}"

DATA="${ROOT}/boot/config/plugins/gpu-tuner"
LIB="${ROOT}/usr/local/lib/gpu-tuner"
EMHTTP="${ROOT}/usr/local/emhttp/plugins/gpu-tuner"
RC="${ROOT}/etc/rc.d/rc.gpu-tuner"
RESET_HELPER="${ROOT}/usr/local/sbin/gpu-tuner-reset-password"
SHUTDOWN="${ROOT}/etc/rc.d/rc.local_shutdown"

if [[ ! -x /usr/bin/python3 ]]; then
    echo "gpu-tuner: /usr/bin/python3 is required (included in Unraid 6.9+)" >&2
    exit 1
fi

check_container_conflict() {
    local docker_cli="${GPU_TUNER_DOCKER:-}"
    if [[ -z "$docker_cli" ]]; then
        # Unit tests use a fake root and must not inspect the host's Docker daemon.
        [[ -n "$ROOT" ]] && return 0
        if [[ -x /usr/bin/docker ]]; then
            docker_cli=/usr/bin/docker
        else
            docker_cli="$(command -v docker 2>/dev/null || true)"
        fi
    fi
    [[ -n "$docker_cli" && -x "$docker_cli" ]] || return 0

    local rows line name image
    rows="$("$docker_cli" ps -a --format '{{.Names}}|{{.Image}}' 2>/dev/null)" || return 0
    local conflicts=()
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        name="${line%%|*}"
        image="${line#*|}"
        case "$image" in
            ghcr.io/0sy/gpu-tuner-unraid|ghcr.io/0sy/gpu-tuner-unraid:*|ghcr.io/0sy/gpu-tuner-unraid@*)
                conflicts+=("${name} (${image})")
                ;;
        esac
    done <<< "$rows"

    if ((${#conflicts[@]} > 0)); then
        {
            echo "gpu-tuner: the GPU Tuner Docker container is still installed:"
            printf '  - %s\n' "${conflicts[@]}"
            echo "The native plugin cannot be installed while the Docker container exists: both control the same GPUs and default to port 8765."
            echo "Back up the container appdata, stop and remove the container, disable its autostart, then install the plugin again."
        } >&2
        return 1
    fi
    return 0
}

check_container_conflict

# Unraid's root filesystem is recreated at boot, so ensure the dedicated service
# account exists on every install/update before starting the unprivileged WebUI.
SERVICE_USER="gpu-tuner"
if [[ -z "$ROOT" ]]; then
    if ! grep -q "^${SERVICE_USER}:" /etc/group 2>/dev/null; then
        groupadd -r "$SERVICE_USER" 2>/dev/null || groupadd "$SERVICE_USER"
    fi
    if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
        useradd -r -g "$SERVICE_USER" -M -d /run/gpu-tuner/ui -s /bin/false "$SERVICE_USER" 2>/dev/null \
            || useradd -g "$SERVICE_USER" -M -d /run/gpu-tuner/ui -s /bin/false "$SERVICE_USER"
    fi
    if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
        echo "gpu-tuner: could not create service account $SERVICE_USER" >&2
        exit 1
    fi
fi

rm -rf "$LIB"
mkdir -p "$LIB" "$EMHTTP" "$DATA" "$(dirname "$RC")" "$(dirname "$RESET_HELPER")"

install -m 0755 \
    "$SRC/gpu-tuner" \
    "$SRC/gpu-tunerd" \
    "$SRC/gpu-tuner-unraid" \
    "$SRC/plugin/scripts/remove.sh" \
    "$LIB/"
install -m 0644 "$SRC/pynvml.py" "$SRC/LICENSE" "$LIB/"
cp -a "$SRC/gpu_tuner" "$LIB/gpu_tuner"
cp -a "$SRC/web" "$LIB/web"
cp -a "$SRC/examples" "$LIB/examples"
find "$LIB" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
chmod -R a+rX "$LIB"

cp -a "$SRC/plugin/emhttp/plugins/gpu-tuner/." "$EMHTTP/"
install -m 0644 "$SRC/icon.png" "$EMHTTP/icon.png"
install -m 0644 "$SRC/icon.png" "$EMHTTP/gpu-tuner.png"
find "$EMHTTP" -type d -exec chmod 0755 {} +
chmod 0755 "$EMHTTP/scripts/"* "$EMHTTP/event/"* 2>/dev/null || true
chmod 0644 "$EMHTTP/"*.page "$EMHTTP/default.cfg" 2>/dev/null || true

install -m 0755 "$SRC/plugin/rc.d/rc.gpu-tuner" "$RC"
install -m 0755 "$SRC/plugin/sbin/gpu-tuner-reset-password" "$RESET_HELPER"

# Keep existing user configuration across updates and reboots.
if [[ ! -f "$DATA/gpu-tuner.cfg" ]]; then
    install -m 0644 "$SRC/plugin/emhttp/plugins/gpu-tuner/default.cfg" "$DATA/gpu-tuner.cfg"
fi

# Remove cached source archives from earlier plugin versions.
find "$DATA" -maxdepth 1 -type f -name 'source-*.tar.gz' ! -name "source-${VERSION}.tar.gz" -delete 2>/dev/null || true

/usr/bin/python3 -I "$LIB/gpu-tuner-unraid" --data "$DATA" init

# Make sure system shutdown stops the supervisor so fans are handed back to the driver.
if [[ ! -f "$SHUTDOWN" ]]; then
    mkdir -p "$(dirname "$SHUTDOWN")"
    printf '#!/bin/bash\n' > "$SHUTDOWN"
    chmod 0755 "$SHUTDOWN"
fi
SHUTDOWN_LINE="${ROOT}/etc/rc.d/rc.gpu-tuner stop >/dev/null 2>&1 || true"
if ! grep -Fqx "$SHUTDOWN_LINE" "$SHUTDOWN" 2>/dev/null; then
    printf '\n# gpu-tuner plugin\n%s\n' "$SHUTDOWN_LINE" >> "$SHUTDOWN"
fi

if [[ -z "$ROOT" && -x "$RC" ]]; then
    "$RC" restart || echo "gpu-tuner: service did not start; see /var/log/gpu-tuner.log" >&2
fi
