#!/usr/bin/env bash
set -euo pipefail

client="${POKEMMO_DIR:-$HOME/PokeMMO}/PokeMMO.sh"
if [[ ! -f "$client" ]]; then
    printf 'PokeMMO client not found: %s. Install it first; see README.md.\n' "$client" >&2
    exit 1
fi
cd -- "$(dirname -- "$client")"
exec bash "$client"
