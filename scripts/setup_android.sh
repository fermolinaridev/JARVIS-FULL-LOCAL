#!/usr/bin/env sh
# macOS/Linux: o mesmo CLI dos scripts .ps1.
# Uso: ./scripts/setup_android.sh [devices|connect|disconnect|diagnose|install APK] [--serial SERIAL]
set -e
root="$(cd "$(dirname "$0")/.." && pwd)"
py="$root/venv/bin/python"
[ -x "$py" ] || py="$root/.venv/bin/python"
[ -x "$py" ] || py=python3
cd "$root"
[ $# -eq 0 ] && set -- devices
set +e
"$py" -m link.usb "$@"
rc=$?
[ "$rc" -eq 2 ] && echo "Instale o adb: brew install android-platform-tools"
exit "$rc"
