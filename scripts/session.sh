#!/usr/bin/env bash
# TTY1 session: Sway. A Direct DRM Moonlight request runs once Sway has released
# the display, then Sway and the launcher start again.
set -uo pipefail

root="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)"
runtime="${XDG_RUNTIME_DIR:-/tmp}"
request="$runtime/slabzero-direct-stream"
rm -f -- "$request"
export SLABZERO_DRM_SESSION=1

while :; do
    sway
    status=$?
    [[ -f "$request" ]] || exit "$status"
    rm -f -- "$request"
    python3 "$root/src/moonlight.py" --direct
    printf '%s\n' "$?" > "$runtime/slabzero-direct-status"
done
