#!/usr/bin/env bash
# Build a private markdown snapshot. Delegates to snapshot.py.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/snapshot.py" "$@"
