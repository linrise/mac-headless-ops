#!/bin/sh
# Local wrapper around tools/public_safe.py.
#
#   ./scripts/check_public_safe.sh [ROOT]
#
# Set PUBLIC_SAFE_DENYLIST_FILE to a file holding extra literal terms
# (one per line) that must never appear in this tree.
set -eu

root="${1:-.}"
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if [ -n "${PUBLIC_SAFE_DENYLIST_FILE:-}" ]; then
    exec python3 "$here/../tools/public_safe.py" --root "$root" \
        --denylist "$PUBLIC_SAFE_DENYLIST_FILE"
fi

exec python3 "$here/../tools/public_safe.py" --root "$root"
