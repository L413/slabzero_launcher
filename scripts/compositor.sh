#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")/.." && pwd)"
exec python3 "$root/compositor_launcher.py" "$@"
