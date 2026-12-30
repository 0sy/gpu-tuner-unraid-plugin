#!/bin/bash
# Remove the GPU Tuner Unraid plugin files. Persistent settings and state stay on flash.
set -u

ROOT="${GPU_TUNER_INSTALL_ROOT:-}"
DATA="${ROOT}/boot/config/plugins/gpu-tuner"
LIB="${ROOT}/usr/local/lib/gpu-tuner"
EMHTTP="${ROOT}/usr/local/emhttp/plugins/gpu-tuner"
RC="${ROOT}/etc/rc.d/rc.gpu-tuner"
RESET_HELPER="${ROOT}/usr/local/sbin/gpu-tuner-reset-password"
SHUTDOWN="${ROOT}/etc/rc.d/rc.local_shutdown"

if [[ -z "$ROOT" && -x "$RC" ]]; then
    "$RC" stop >/dev/null 2>&1 || true
fi

rm -rf "$LIB" "$EMHTTP"
rm -f "$RC" "$RESET_HELPER"

if [[ -f "$SHUTDOWN" ]]; then
    sed -i '/^# gpu-tuner plugin$/,+1d' "$SHUTDOWN" 2>/dev/null || true
fi

find "$DATA" -maxdepth 1 -type f -name 'source-*.tar.gz' -delete 2>/dev/null || true

echo "GPU Tuner plugin files removed."
echo "Persistent settings and saved GPU state remain in $DATA; delete that folder for a clean slate."
