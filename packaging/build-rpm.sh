#!/bin/sh
# Builds dist/yewpipe-desktop-<version>-1.noarch.rpm  (needs rpmbuild:  sudo dnf install rpm-build)
# For Fedora and openSUSE. Like the .deb, the package downloads its Python dependencies into a private
# virtualenv when it is installed.
set -e
here="$(cd "$(dirname "$0")/.." && pwd)"
version="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/yewpipe_desktop/__init__.py")"
pkg=yewpipe-desktop
id=io.github.dawgydawgydawg.YewPipeDesktop
top="$(mktemp -d)"
trap 'rm -rf "$top"' EXIT
root="$top/stage"

install -d "$root/opt/$pkg/app" "$root/usr/bin" "$root/usr/share/applications" \
           "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/doc/$pkg" "$root/usr/share/licenses/$pkg" \
           "$root/usr/share/metainfo"

# --- application files
cp -r "$here/yewpipe_desktop" "$root/opt/$pkg/app/"
find "$root/opt/$pkg/app" -name __pycache__ -prune -exec rm -rf {} +
cp "$here/requirements.txt" "$root/opt/$pkg/"
cp "$here/data/$id.desktop" "$root/usr/share/applications/"
cp "$here/data/$id.svg" "$root/usr/share/icons/hicolor/scalable/apps/"
cp "$here/data/$id.metainfo.xml" "$root/usr/share/metainfo/"
cp "$here/README.md" "$root/usr/share/doc/$pkg/"
cp "$here/LICENSE" "$root/usr/share/licenses/$pkg/"

# --- launchers
cat > "$root/usr/bin/$pkg" <<'L'
#!/bin/sh
if [ ! -x /opt/yewpipe-desktop/venv/bin/python ]; then
    echo "YewPipe Desktop is not set up yet (its download failed during installation)." >&2
    echo "Go online, then run:  sudo yewpipe-desktop-update" >&2
    exit 1
fi
export PYTHONPATH=/opt/yewpipe-desktop/app${PYTHONPATH:+:$PYTHONPATH}
exec /opt/yewpipe-desktop/venv/bin/python -m yewpipe_desktop "$@"
L
cat > "$root/usr/bin/$pkg-update" <<'L'
#!/bin/sh
# YouTube changes often; keep the extractor current.  Usage: sudo yewpipe-desktop-update
[ "$(id -u)" = 0 ] || { echo "Run as root:  sudo $0"; exit 1; }
# no virtualenv yet: the download failed when the package was installed, so do that step now
[ -x /opt/yewpipe-desktop/venv/bin/pip ] || exec /opt/yewpipe-desktop/setup-venv
exec /opt/yewpipe-desktop/venv/bin/pip install --disable-pip-version-check --upgrade yt-dlp
L
cat > "$root/opt/$pkg/setup-venv" <<'L'
#!/bin/sh
# Creates /opt/yewpipe-desktop/venv and downloads the Python dependencies into it (run as root).
set -e
app=/opt/yewpipe-desktop
echo "yewpipe-desktop: installing Python dependencies (PySide6, yt-dlp, python-mpv) - this downloads ~200 MB..."
rm -rf "$app/venv"
python3 -m venv "$app/venv"
if ! "$app/venv/bin/pip" install --disable-pip-version-check --no-input --no-cache-dir -r "$app/requirements.txt"; then
    rm -rf "$app/venv"
    echo "yewpipe-desktop: could not download the Python dependencies from PyPI (offline or blocked?)." >&2
    echo "Fix the connection, then run:  sudo yewpipe-desktop-update" >&2
    exit 1
fi
"$app/venv/bin/python" -m compileall -q "$app/app" >/dev/null 2>&1 || true
L
chmod 755 "$root/usr/bin/$pkg" "$root/usr/bin/$pkg-update" "$root/opt/$pkg/setup-venv"

cat > "$top/$pkg.spec" <<'S'
%global debug_package %{nil}
%global __os_install_post %{nil}
Name:           yewpipe-desktop
Version:        %{ver}
Release:        1
Summary:        Privacy-friendly YouTube client, inspired by NewPipe
License:        GPL-3.0-or-later
URL:            https://github.com/dawgydawgydawg/YewPipeDesktop
BuildArch:      noarch
AutoReqProv:    no
Requires:       python3 >= 3.10
# libraries the PySide6 and python-mpv wheels load at run time (libmpv, then everything Qt's core
# libraries and its X11 and Wayland plugins link to), named by file so that the same package installs
# on Fedora and openSUSE
Requires:       libmpv.so.2()(64bit)
Requires:       libEGL.so.1()(64bit)
Requires:       libGL.so.1()(64bit)
Requires:       libX11.so.6()(64bit)
Requires:       libX11-xcb.so.1()(64bit)
Requires:       libxcb.so.1()(64bit)
Requires:       libxcb-cursor.so.0()(64bit)
Requires:       libxcb-glx.so.0()(64bit)
Requires:       libxcb-icccm.so.4()(64bit)
Requires:       libxcb-image.so.0()(64bit)
Requires:       libxcb-keysyms.so.1()(64bit)
Requires:       libxcb-randr.so.0()(64bit)
Requires:       libxcb-render.so.0()(64bit)
Requires:       libxcb-render-util.so.0()(64bit)
Requires:       libxcb-shape.so.0()(64bit)
Requires:       libxcb-shm.so.0()(64bit)
Requires:       libxcb-sync.so.1()(64bit)
Requires:       libxcb-util.so.1()(64bit)
Requires:       libxcb-xfixes.so.0()(64bit)
Requires:       libxcb-xkb.so.1()(64bit)
Requires:       libxkbcommon.so.0()(64bit)
Requires:       libxkbcommon-x11.so.0()(64bit)
Requires:       libwayland-client.so.0()(64bit)
Requires:       libwayland-cursor.so.0()(64bit)
Requires:       libwayland-egl.so.1()(64bit)
Requires:       libwayland-server.so.0()(64bit)
Requires:       libdrm.so.2()(64bit)
Requires:       libfontconfig.so.1()(64bit)
Requires:       libfreetype.so.6()(64bit)
Requires:       libdbus-1.so.3()(64bit)
Requires:       libglib-2.0.so.0()(64bit)
Requires:       libgthread-2.0.so.0()(64bit)
Requires:       libpulse.so.0()(64bit)
Requires:       libva.so.2()(64bit)
Requires:       libva-drm.so.2()(64bit)
Requires:       libgssapi_krb5.so.2()(64bit)
Requires:       libz.so.1()(64bit)
Requires:       libzstd.so.1()(64bit)
Requires:       libbrotlidec.so.1()(64bit)
Recommends:     /usr/bin/ffmpeg
Recommends:     /usr/bin/mpv
Recommends:     /usr/bin/node

%description
Lightweight desktop YouTube client: search, trending, channels, playlists, local
subscriptions and feed, history, play queue, audio-only and popup playback,
downloads. No account, no API key, no tracking; all data stays on this computer.
Uses yt-dlp for extraction and libmpv for playback.

The Python dependencies are installed into a private virtualenv in
/opt/yewpipe-desktop/venv when the package is installed (internet required).
Run "sudo yewpipe-desktop-update" to update yt-dlp when YouTube changes.

%install
mkdir -p %{buildroot}
cp -a %{stage}/. %{buildroot}/

%post
# a failed download must not leave the package half-installed: the launcher then says what to run
/opt/yewpipe-desktop/setup-venv || :

%preun
if [ "$1" = 0 ]; then          # real removal, not an upgrade
    rm -rf /opt/yewpipe-desktop/venv
    find /opt/yewpipe-desktop -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || :
fi

%files
/opt/yewpipe-desktop
/usr/bin/yewpipe-desktop
/usr/bin/yewpipe-desktop-update
/usr/share/applications/io.github.dawgydawgydawg.YewPipeDesktop.desktop
/usr/share/icons/hicolor/scalable/apps/io.github.dawgydawgydawg.YewPipeDesktop.svg
/usr/share/metainfo/io.github.dawgydawgydawg.YewPipeDesktop.metainfo.xml
%doc /usr/share/doc/yewpipe-desktop
%license /usr/share/licenses/yewpipe-desktop
S

mkdir -p "$here/dist"
rpmbuild -bb --quiet --define "_topdir $top/rpmbuild" --define "ver $version" --define "stage $root" \
         --define "_rpmdir $here/dist" --define "_build_name_fmt %%{NAME}-%%{VERSION}-%%{RELEASE}.%%{ARCH}.rpm" \
         "$top/$pkg.spec"
echo "Built $here/dist/$pkg-$version-1.noarch.rpm"
