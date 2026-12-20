#!/usr/bin/env bash
# Single verification gate: syntax checks plus the offline fixture test suite.
set -euo pipefail
cd "$(dirname "$0")"

bash -n pfetch
python3 -m py_compile lib/pfetch_helper.py
if command -v shellcheck >/dev/null 2>&1; then
    shellcheck pfetch
else
    echo 'shellcheck not installed; syntax check only'
fi

if python3 -c 'import pytest' >/dev/null 2>&1; then
    exec python3 -m pytest -q tests
fi
exec python3 -m unittest discover -s tests -v
