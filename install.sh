#!/bin/sh
# Installs NewPipe Desktop for the current user (venv + launcher + menu entry).
set -e
here="$(cd "$(dirname "$0")" && pwd)"
venv="${XDG_DATA_HOME:-$HOME/.local/share}/newpipe-desktop/venv"
python3 -m venv "$venv"
"$venv/bin/pip" install --upgrade pip >/dev/null
"$venv/bin/pip" install "$here"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps"
ln -sf "$venv/bin/newpipe-desktop" "$HOME/.local/bin/newpipe-desktop"
cp "$here/data/newpipe-desktop.desktop" "$HOME/.local/share/applications/"
cp "$here/data/newpipe-desktop.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/"
echo "Installed. Run: newpipe-desktop   (optional: sudo apt install mpv ffmpeg)"
