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
if ! grep -q 'rc.gpu-tuner stop' "$SHUTDOWN"; then
    printf '\n# gpu-tuner plugin\n%s/etc/rc.d/rc.gpu-tuner stop >/dev/null 2>&1 || true\n' "$ROOT" >> "$SHUTDOWN"
fi

if [[ -z "$ROOT" && -x "$RC" ]]; then
    "$RC" restart || echo "gpu-tuner: service did not start; see /var/log/gpu-tuner.log" >&2
fi
