#!/bin/sh
# Installs YewPipe Desktop for the current user (venv + launcher + menu entry).
set -e
here="$(cd "$(dirname "$0")" && pwd)"
venv="${XDG_DATA_HOME:-$HOME/.local/share}/yewpipe-desktop/venv"
python3 -m venv "$venv"
"$venv/bin/pip" install --upgrade pip >/dev/null
"$venv/bin/pip" install "$here"
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps"
ln -sf "$venv/bin/yewpipe-desktop" "$HOME/.local/bin/yewpipe-desktop"
cp "$here/data/io.github.dawgydawgydawg.YewPipeDesktop.desktop" "$HOME/.local/share/applications/"
cp "$here/data/io.github.dawgydawgydawg.YewPipeDesktop.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/"
echo "Installed. Run: yewpipe-desktop   (optional: sudo apt install mpv ffmpeg)"
