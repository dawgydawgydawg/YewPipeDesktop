#!/bin/sh
# Starts YewPipe Desktop. On first run it creates a private virtualenv (.venv) and installs the
# Python dependencies into it, so nothing is installed system-wide.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
    echo "First run: creating .venv and installing dependencies (a few minutes)..."
    python3 -m venv .venv || { echo "python3-venv is missing. Try: sudo apt install python3-venv"; exit 1; }
    .venv/bin/pip install --upgrade pip >/dev/null
    .venv/bin/pip install -r requirements.txt
fi
exec .venv/bin/python -m yewpipe_desktop "$@"
