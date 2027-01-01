#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run inside a fresh, disposable ARM64 Debian 13 test image.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
source tools/apt.sh
refresh_apt
install_apt --no-install-recommends ca-certificates python3 python3-pyqt6 libqt6svg6 \
    python3-xlib libglib2.0-bin dbus dbus-x11 xvfb xauth fonts-dejavu-core mesa-vulkan-drivers libgl1-mesa-dri \
    labwc wlrctl libwayland-egl1 libegl-mesa0
mkdir -p /opt/luminux-cutefish/current/store
echo '[]' > /opt/luminux-cutefish/current/store/catalog.json
cp app/src/main/assets/{artcraft,artcraft_launch,cutefish-store,deb_installer}.py /tmp
chmod 755 /tmp/artcraft_launch.py
cp -r app/src/main/assets/artcraft-icons /tmp/
chmod 755 /tmp/cutefish-store.py
ln -s /tmp/cutefish-store.py /tmp/luminux-store
useradd -m -s /bin/bash studio
dbus-uuidgen --ensure
install -d -m 700 -o studio /tmp/luminux-bin
export PATH="/tmp/luminux-bin:$PATH"
runuser -u studio -- python3 tools/check-artcraft-ui.py
runuser -u studio -- python3 tools/check-artcraft.py

# Exercise the unprivileged Store and the separate package worker. Only
# this disposable guest owns its dpkg database. Never invoke APT on the host.
install -d -m 700 -o studio /tmp/deb-test
echo '1 none idle off' > /tmp/luminux-store.status
deb_test() {
    runuser -u studio -- env XDG_RUNTIME_DIR=/tmp/deb-test QT_QPA_PLATFORM=offscreen \
        LUMINUX_CATALOG_INSTALL=1 timeout 30 python3 tools/check-deb.py "$@"
}
deb_worker() {
    local source="/tmp/deb-test/$1" staged=/tmp/luminux-local.deb digest result=0
    digest=$(sha256sum < "$source" | cut -d' ' -f1)
    rm -f "$staged"
    case "${3:-}" in
        confirmed)
            test -f "/tmp/luminux-install-debfile-$digest.request"
            rm "/tmp/luminux-install-debfile-$digest.request"
            mv "/tmp/luminux-deb-$digest.deb" "$staged" ;;
        tamper) cp "$source" "$staged"; echo changed >> "$staged" ;;
        symlink) ln -s "$source" "$staged" ;;
        *) cp "$source" "$staged" ;;
    esac
    /bin/sh -ec '. tools/apt.sh; live_store "$1"' worker "install-debfile-$digest" || result=$?
    rm -f "$staged"
    test "$result" = "$2" || { echo "Unexpected worker status $result for $1 (expected $2)"; exit 1; }
}
deb_test fixtures
deb_worker wrong.deb 107
deb_worker bad.deb 107
deb_worker first.deb 107 symlink
deb_worker first.deb 107 tamper
deb_test cancel first.deb
deb_test Install first.deb
deb_worker first.deb 0 confirmed
deb_test installed first.deb
deb_worker first.deb 108
apt-mark hold luminux-demo
deb_worker next.DEB 108
apt-mark unhold luminux-demo
deb_test Update next.DEB
deb_worker next.DEB 0 confirmed
deb_test installed next.DEB
deb_worker first.deb 108
deb_test installed next.DEB

if [ "${1:-}" = updates ]; then
    exec bash ci/artcraft-updates.sh
fi

# Use the complete package worker on one app. Reuse that signed Debian
# refresh for the rest so we don't fetch the same index ten times.
live_store install-artcraft-anicraft
export APT_CONFIG=/tmp/luminux-apt.conf
# The first package can enroll its signed repository in postinst. Production
# refreshes every configured source before each transaction. Fetch just this
# newly added index once before reusing the same lists for the other editors.
if list=$(artcraft_default_source); then
    apt-get -o Dir::Etc::SourceList="$list" -o Dir::Etc::SourceParts=- \
        -o APT::Update::Error-Mode=any -o Acquire::Retries=2 update
fi
store_refresh() { test "$(dpkg --print-architecture)" = arm64; }
for slug in photocraft vectorcraft filmcraft lightcraft effectcraft designcraft pdfcraft texturecraft materialcraft; do
    artcraft_install "$slug"
done
test -x /usr/bin/zenity
install -d -m 700 -o studio /tmp/runtime
runuser -u studio -- python3 - <<'PY'
from pathlib import Path
import runpy
api = runpy.run_path("/tmp/luminux-store")
api["sync_icons"]()
apps = api["artcraft_catalog"]()
assert len(apps) == 10
for slug, app in apps.items():
    desktop = Path(f"/usr/share/applications/ai.storyteller.{slug}.desktop")
    assert app.installed and api["shell_launcher"](app) == desktop
    assert (Path("/tmp/luminux-bin") / slug).samefile("/tmp/artcraft_launch.py")
    assert api["launch_args"](app) == ("/usr/bin/gio", ["launch", str(desktop)])
    tile, = Path("/tmp/luminux-icons").glob(f"*-{desktop.stem}.png")
    assert tile.stat().st_size > 0
print("Verified all ten installed Store entries, desktop IDs and shell icons")
PY
# Exercise the Store's actual modal dialog and both transports in a scratch
# profile. This verifies policy, independently of the Wayland command checks.
runuser -u studio -- env XDG_RUNTIME_DIR=/tmp/runtime XDG_CURRENT_DESKTOP=Cutefish \
    WAYLAND_DISPLAY=cutefish-0 QT_QPA_PLATFORM=offscreen timeout 90 \
    python3 ci/cutefish-settings-test.py --store-ui
runuser -u studio -- env XDG_RUNTIME_DIR=/tmp/runtime LIBGL_ALWAYS_SOFTWARE=1 \
    xvfb-run -a -s '-screen 0 1440x900x24' dbus-run-session -- python3 -u ci/artcraft-smoke.py
# The nested Cutefish desktop has no XWayland server. Require the
# compositor to report each mapped native window with X11 unavailable.
runuser -u studio -- env -u DISPLAY XDG_RUNTIME_DIR=/tmp/runtime LIBGL_ALWAYS_SOFTWARE=1 \
    XDG_SESSION_TYPE=wayland dbus-run-session -- bash -ec '
    WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=1 WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
        WAYLAND_DEBUG=server labwc 2>"$XDG_RUNTIME_DIR/wire" &
    wm=$!
    trap "kill $wm || true" EXIT
    for n in {1..100}; do
        for path in "$XDG_RUNTIME_DIR"/wayland-*; do
            if [ -S "$path" ]; then export WAYLAND_DISPLAY="${path##*/}"; break 2; fi
        done
        sleep .1
    done
    test -n "$WAYLAND_DISPLAY" || { tail -40 "$XDG_RUNTIME_DIR/wire"; exit 1; }
    python3 -u ci/artcraft-smoke.py --wayland || {
        grep -F .set_app_id "$XDG_RUNTIME_DIR/wire" | tail -40
        exit 1
    }
'
