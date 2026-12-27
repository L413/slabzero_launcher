#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${WSL_DISTRO_NAME:-}" ]]; then
    echo "This script must be run from a WSL distribution." >&2
    exit 1
fi

if ! command -v wt.exe >/dev/null 2>&1; then
    echo "Windows Terminal (wt.exe) was not found on PATH." >&2
    exit 1
fi

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
exec wt.exe -w new wsl.exe --distribution "$WSL_DISTRO_NAME" --cd "$root"