#!/bin/sh
# Builds the .deb and the .rpm in clean containers, installs each one, starts the app with fake data
# and removes it again. Needs podman (or docker: ENGINE=docker). Packages land in dist/.
#   ./packaging/container-test.sh [deb|ubuntu|rpm|suse]...      (default: deb rpm)
set -e
here="$(cd "$(dirname "$0")/.." && pwd)"
engine="${ENGINE:-podman}"
mkdir -p "$here/dist"
[ $# -gt 0 ] || set -- deb rpm

# shared by every container: copy the source, and after installing, check the app really starts
prep='mkdir /work && cd /src && tar c --exclude=.venv --exclude=dist --exclude=.git . | tar x -C /work && cd /work'
check='yewpipe-desktop --version
/opt/yewpipe-desktop/venv/bin/python -c "import mpv; print(\"libmpv loads\")"
# the test run below has no screen, so check separately that the X11 and Wayland parts of Qt find their libraries
qt=$(/opt/yewpipe-desktop/venv/bin/python -c "import os, PySide6; print(os.path.dirname(PySide6.__file__))")/Qt
ldd $qt/plugins/platforms/libqxcb.so $qt/plugins/platforms/libqwayland*.so $qt/lib/libQt6Multimedia.so.6 >/tmp/ldd.log
if grep "not found" /tmp/ldd.log; then
    echo "system libraries missing"; exit 1
fi
echo "Qt finds its X11, Wayland and audio libraries"
rc=0; QT_QPA_PLATFORM=offscreen timeout 20 yewpipe-desktop --mock >/tmp/run.log 2>&1 || rc=$?
[ "$rc" = 124 ] || { cat /tmp/run.log; echo "app stopped by itself (exit $rc)"; exit 1; }
echo "app ran for 20 s with fake data"'
run() { "$engine" run --rm --memory 3g --security-opt label=disable -v "$here:/src:ro" -v "$here/dist:/out" "$@"; }

for what in "$@"; do
    echo "=== $what"
    case "$what" in
    deb) run docker.io/library/debian:13 sh -ec "
            export DEBIAN_FRONTEND=noninteractive
            apt-get -qq update >/dev/null
            $prep
            ./packaging/build-deb.sh && cp dist/*.deb /out/
            apt-get -qq install -y ./dist/*.deb >/tmp/apt.log 2>&1 || { tail -40 /tmp/apt.log; exit 1; }
            $check
            apt-get -qq remove -y yewpipe-desktop >/dev/null
            [ ! -e /opt/yewpipe-desktop/venv ] && echo 'removed cleanly'" ;;
    ubuntu) # installs the .deb built by the 'deb' step
         run docker.io/library/ubuntu:24.04 sh -ec "
            export DEBIAN_FRONTEND=noninteractive
            apt-get -qq update >/dev/null
            apt-get -qq install -y /out/yewpipe-desktop_*_all.deb >/tmp/apt.log 2>&1 || { tail -40 /tmp/apt.log; exit 1; }
            $check
            apt-get -qq remove -y yewpipe-desktop >/dev/null
            [ ! -e /opt/yewpipe-desktop/venv ] && echo 'removed cleanly'" ;;
    rpm) run registry.fedoraproject.org/fedora:latest sh -ec "
            dnf -q -y install rpm-build >/dev/null 2>&1
            $prep
            ./packaging/build-rpm.sh && cp dist/*.rpm /out/
            dnf -q -y install ./dist/*.rpm >/tmp/dnf.log 2>&1 || { tail -40 /tmp/dnf.log; exit 1; }
            $check
            dnf -q -y remove yewpipe-desktop >/dev/null 2>&1
            [ ! -e /opt/yewpipe-desktop/venv ] && echo 'removed cleanly'" ;;
    suse) # installs the .rpm built by the 'rpm' step
         run registry.opensuse.org/opensuse/tumbleweed:latest sh -ec "
            zypper -q -n install --allow-unsigned-rpm /out/yewpipe-desktop-*.noarch.rpm >/tmp/zypper.log 2>&1 || { tail -40 /tmp/zypper.log; exit 1; }
            $check
            zypper -q -n remove yewpipe-desktop >/dev/null
            [ ! -e /opt/yewpipe-desktop/venv ] && echo 'removed cleanly'" ;;
    *) echo "unknown: $what"; exit 2 ;;
    esac
done
echo "=== all passed: $*"
