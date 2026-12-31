#!/usr/bin/env bash
# setup.sh: developer setup on Linux Mint / Ubuntu. Makes .venv and runs the tests.
#   ./setup.sh          then:  .venv/bin/python main.py --demo
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv || { echo "Run: sudo apt install python3-venv"; exit 1; }
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements-dev.txt
.venv/bin/python -m pytest -q
echo
# The tests run without a window, so they pass even when Qt cannot open one.
plugin=$(find .venv -name libqxcb.so -print -quit)
missing=$(ldd "$plugin" | awk '/not found/ {print $1}' | sort -u)
if [ -n "$missing" ]; then
    echo "The program cannot open a window yet. Missing: $missing"
    echo "Run: sudo apt install libxcb-cursor0"
    exit 1
fi
echo "Ready. Try the demo:  .venv/bin/python main.py --demo"
