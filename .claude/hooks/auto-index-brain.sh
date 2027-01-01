#!/usr/bin/env bash
# Rebuild brain/index.md after brain writes. Safe to invoke with bash even if
# the executable bit is missing or the file was checked out with CRLF.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/brain_index.py" --hook
