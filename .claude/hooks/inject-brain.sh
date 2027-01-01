#!/usr/bin/env bash
# Refresh the brain index, then inject a short category summary at session start.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/brain_index.py" --hook
