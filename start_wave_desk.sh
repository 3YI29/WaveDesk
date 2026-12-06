#!/bin/sh
set -eu
cd "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    printf '%s\n' "WaveDesk requires Python 3.10 or newer." >&2
    exit 1
fi
mkdir -p data/tmp
export TMPDIR="$PWD/data/tmp" PIP_CACHE_DIR="$PWD/data/pip_cache"
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
.venv/bin/python -m pip install -r requirements.txt
exec .venv/bin/python desktop_app.py "$@"
