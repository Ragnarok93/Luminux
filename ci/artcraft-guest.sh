#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run inside a fresh, disposable ARM64 Debian 13 test image.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1
source tools/apt.sh
refresh_apt
install_apt --no-install-recommends ca-certificates python3 python3-pyqt6 libqt6svg6 \
    python3-xlib libglib2.0-bin dbus dbus-x11 xvfb xauth fonts-dejavu-core mesa-vulkan-drivers libgl1-mesa-dri
mkdir -p /opt/luminux-cutefish/current/store
cp app/src/main/assets/{artcraft,cutefish-store}.py /tmp
useradd -m -s /bin/bash studio
dbus-uuidgen --ensure
runuser -u studio -- python3 tools/check-artcraft-ui.py
runuser -u studio -- python3 tools/check-artcraft.py
# Use the complete package worker on one app. Reuse that signed Debian
# refresh for the rest so we don't fetch the same index ten times.
live_store install-artcraft-anicraft
export APT_CONFIG=/tmp/luminux-apt.conf
store_refresh() { test "$(dpkg --print-architecture)" = arm64; }
for slug in photocraft vectorcraft filmcraft lightcraft effectcraft designcraft pdfcraft texturecraft materialcraft; do
    artcraft_install "$slug"
done
install -d -m 700 -o studio /tmp/runtime
runuser -u studio -- env XDG_RUNTIME_DIR=/tmp/runtime LIBGL_ALWAYS_SOFTWARE=1 \
    xvfb-run -a -s '-screen 0 1440x900x24' dbus-run-session -- python3 -u ci/artcraft-smoke.py
