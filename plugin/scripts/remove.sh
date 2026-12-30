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
RUNTIME="${ROOT}/run/gpu-tuner"
PIDFILE="${ROOT}/var/run/gpu-tuner.pid"

if [[ -z "$ROOT" && -x "$RC" ]]; then
    "$RC" stop >/dev/null 2>&1 || true
fi

rm -rf "$LIB" "$EMHTTP" "$RUNTIME"
rm -f "$RC" "$RESET_HELPER" "$PIDFILE"

SHUTDOWN_LINE="${ROOT}/etc/rc.d/rc.gpu-tuner stop >/dev/null 2>&1 || true"
if [[ -f "$SHUTDOWN" ]]; then
    tmp="$(mktemp "${SHUTDOWN}.XXXXXX" 2>/dev/null || true)"
    if [[ -n "$tmp" ]]; then
        if awk -v cmd="$SHUTDOWN_LINE" '
            $0 == "# gpu-tuner plugin" { pending = $0; next }
            pending != "" {
                if ($0 == cmd) { pending = ""; next }
                print pending; pending = "";
            }
            { print }
            END { if (pending != "") print pending }
        ' "$SHUTDOWN" > "$tmp"; then
            mv -f "$tmp" "$SHUTDOWN"
        else
            rm -f "$tmp"
        fi
    fi
fi

find "$DATA" -maxdepth 1 -type f -name 'source-*.tar.gz' -delete 2>/dev/null || true

echo "GPU Tuner plugin files removed."
echo "Persistent settings and saved GPU state remain in $DATA; delete that folder for a clean slate."
echo "Retained files include the WebUI password hash, remembered session digests, hosts.json and ssh/ private keys."
