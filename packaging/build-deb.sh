#!/bin/sh
# Builds dist/yewpipe-desktop_<version>_all.deb  (needs only dpkg-deb)
set -e
here="$(cd "$(dirname "$0")/.." && pwd)"
version="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/yewpipe_desktop/__init__.py")"
pkg=yewpipe-desktop
root="$(mktemp -d)/$pkg"
trap 'rm -rf "$(dirname "$root")"' EXIT

install -d "$root/DEBIAN" "$root/opt/$pkg/app" "$root/usr/bin" "$root/usr/share/applications" \
           "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/doc/$pkg" "$root/usr/share/metainfo"

# --- application files
cp -r "$here/yewpipe_desktop" "$root/opt/$pkg/app/"
find "$root/opt/$pkg/app" -name __pycache__ -prune -exec rm -rf {} +
cp "$here/requirements.txt" "$root/opt/$pkg/"
cp "$here/data/io.github.dawgydawgydawg.YewPipeDesktop.desktop" "$root/usr/share/applications/"
cp "$here/data/io.github.dawgydawgydawg.YewPipeDesktop.svg" "$root/usr/share/icons/hicolor/scalable/apps/"
cp "$here/data/io.github.dawgydawgydawg.YewPipeDesktop.metainfo.xml" "$root/usr/share/metainfo/"
cp "$here/README.md" "$root/usr/share/doc/$pkg/"
cat > "$root/usr/share/doc/$pkg/copyright" <<'C'
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: yewpipe-desktop

Files: *
Copyright: YewPipe Desktop contributors
License: GPL-3.0+
 This program is free software: you can redistribute it and/or modify it under the terms of the
 GNU General Public License as published by the Free Software Foundation, either version 3 of the
 License, or (at your option) any later version.
 On Debian systems the full text is in /usr/share/common-licenses/GPL-3.
C

# --- launchers
cat > "$root/usr/bin/$pkg" <<'L'
#!/bin/sh
export PYTHONPATH=/opt/yewpipe-desktop/app${PYTHONPATH:+:$PYTHONPATH}
exec /opt/yewpipe-desktop/venv/bin/python -m yewpipe_desktop "$@"
L
cat > "$root/usr/bin/$pkg-update" <<'L'
#!/bin/sh
# YouTube changes often; keep the extractor current.  Usage: sudo yewpipe-desktop-update
[ "$(id -u)" = 0 ] || { echo "Run as root:  sudo $0"; exit 1; }
exec /opt/yewpipe-desktop/venv/bin/pip install --disable-pip-version-check --upgrade yt-dlp
L
chmod 755 "$root/usr/bin/$pkg" "$root/usr/bin/$pkg-update"

# --- maintainer scripts
cat > "$root/DEBIAN/postinst" <<'P'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    app=/opt/yewpipe-desktop
    echo "yewpipe-desktop: installing Python dependencies (PySide6, yt-dlp, python-mpv) - this downloads ~200 MB..."
    rm -rf "$app/venv"
    python3 -m venv "$app/venv"
    if ! "$app/venv/bin/pip" install --disable-pip-version-check --no-input --no-cache-dir -r "$app/requirements.txt"; then
        rm -rf "$app/venv"
        echo "yewpipe-desktop: could not download the Python dependencies from PyPI (offline or blocked?)." >&2
        echo "Fix the connection, then run:  sudo dpkg-reconfigure yewpipe-desktop" >&2
        exit 1
    fi
    "$app/venv/bin/python" -m compileall -q "$app/app" >/dev/null 2>&1 || true
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor 2>/dev/null || true
fi
exit 0
P
cat > "$root/DEBIAN/prerm" <<'P'
#!/bin/sh
set -e
case "$1" in remove|purge|upgrade|deconfigure) rm -rf /opt/yewpipe-desktop/venv ;; esac
find /opt/yewpipe-desktop -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
exit 0
P
chmod 755 "$root/DEBIAN/postinst" "$root/DEBIAN/prerm"

size=$(du -sk "$root" | cut -f1)
cat > "$root/DEBIAN/control" <<C
Package: $pkg
Version: $version
Section: video
Priority: optional
Architecture: all
Installed-Size: $size
Maintainer: YewPipe Desktop Packagers <noreply@example.invalid>
Depends: python3 (>= 3.10), python3-venv, libmpv2 | libmpv1, libegl1, libgl1, libx11-6, libx11-xcb1, libxcb1, libxcb-cursor0, libxcb-glx0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render0, libxcb-render-util0, libxcb-shape0, libxcb-shm0, libxcb-sync1, libxcb-util1, libxcb-xfixes0, libxcb-xinerama0, libxcb-xkb1, libxkbcommon0, libxkbcommon-x11-0, libwayland-client0, libwayland-cursor0, libwayland-egl1, libfontconfig1, libfreetype6, libdbus-1-3, libglib2.0-0t64 | libglib2.0-0, libpulse0
Recommends: ffmpeg, mpv, nodejs | deno
Homepage: https://github.com/dawgydawgydawg/YewPipeDesktop
Description: Privacy-friendly YouTube client, inspired by NewPipe
 Lightweight desktop YouTube client: search, trending, channels, playlists, local
 subscriptions and feed, history, play queue, audio-only and popup playback,
 downloads. No account, no API key, no tracking; all data stays on this computer.
 Uses yt-dlp for extraction and libmpv for playback.
 .
 The Python dependencies are installed into a private virtualenv in
 /opt/yewpipe-desktop/venv when the package is configured (internet required).
 Run "sudo yewpipe-desktop-update" to update yt-dlp when YouTube changes.
C

mkdir -p "$here/dist"
out="$here/dist/${pkg}_${version}_all.deb"
dpkg-deb --root-owner-group --build "$root" "$out" >/dev/null
echo "Built $out"
