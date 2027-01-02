#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive CCACHE_DIR=/cc CCACHE_MAXSIZE=1G
trap 'ccache -s || true; chmod -R a+rX /cc' EXIT
apt-get -o Acquire::Retries=3 update -qq
apt-get -o Acquire::Retries=3 install --no-install-recommends -y -qq build-essential cmake python3 ccache ninja-build pkg-config curl gpg ca-certificates \
 gettext qtbase5-private-dev qt6-base-private-dev libgtk-3-dev libpulse-dev libcrypt-dev libxcursor-dev libexpat1-dev \
 libarchive-dev libbz2-dev libcurl4-openssl-dev libfuse3-dev liblzfse-dev liblzma-dev libmtp-dev libsmbclient-dev libssh-dev libzip-dev zlib1g-dev \
 libabsl20240722 libhwy1t64 liblcms2-2 libopenjp2-7 libharfbuzz-subset0 \
 libjpeg62-turbo libwebp7 libwebpdemux2 libtiff6 libheif1 libwayland-dev libwayland-bin wayland-protocols libseat-dev libdrm-dev libgbm-dev libvulkan-dev libegl-dev libgles-dev \
 libegl-mesa0 libgl1-mesa-dri \
 libxkbcommon-dev libinput-dev libudev-dev libpam0g-dev libpipewire-0.3-dev libspa-0.2-dev libsystemd-dev \
 libharfbuzz-dev libfreetype-dev libfontconfig-dev libicu-dev libxcb1-dev libxcb-composite0-dev libxcb-xfixes0-dev libxcb-shape0-dev libxcb-sync-dev
url=https://download.cutefish.org/debian
pin=5F527F0CB9764BA0AF99BAE5F4A430BC9E1091A7
mkdir -m 700 /root/.gnupg
mkdir /work
cd /work
# Check the live direct-frame control protocol before the full compositor build.
c++ -std=c++17 -O2 -Wall -Werror /out/sources/cutefish-direct-test.cpp -o check-direct
./check-direct
c++ -std=c++17 -O2 -Wall -Werror /out/sources/cutefish-controls-css-test.cpp $(pkg-config --cflags --libs gtk+-3.0) -o check-css
./check-css
wayland-scanner client-header /out/sources/cutefish-frame-check.xml luminux-frame-check-client-protocol.h
wayland-scanner private-code /out/sources/cutefish-frame-check.xml luminux-frame-check.c
gcc -O2 -Wall -Werror -Wl,-z,relro,-z,now,-z,max-page-size=16384 -I. luminux-frame-check.c /out/sources/cutefish-client-gl.c \
    $(pkg-config --cflags --libs egl glesv2 wayland-client wayland-egl) -o /out/guest/luminux-client-gl
gcc -O2 -Wall -Werror -Wl,-z,relro,-z,now,-z,max-page-size=16384 -I. luminux-frame-check.c /out/sources/cutefish-client-vk.c \
    $(pkg-config --cflags --libs vulkan wayland-client) -o /out/guest/luminux-client-vk
# Exercise Audacity's single-instance protocol without a host IPC namespace.
gcc -std=gnu11 -O2 -Wall -Wextra -Werror -shared -fPIC -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 \
    /out/sources/cutefish-audacity-ipc.c -ldl -o /out/guest/luminux-audacity-ipc.so
gcc -std=gnu11 -O2 -Wall -Wextra -Werror /out/sources/cutefish-audacity-ipc-test.c -o /work/audacity
cp /out/guest/luminux-audacity-ipc.so /tmp/luminux-audacity-ipc.so
runuser -u nobody -- /work/audacity
rm /tmp/luminux-audacity-ipc.so
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-time 45 --max-filesize 1048576 "$url/cutefish.asc" -o /work/cutefish.asc
test "$(gpg --batch --no-options --with-colons --show-keys cutefish.asc | awk -F: '$1=="pub" {p=1} $1=="fpr" && p {print $10;p=0}')" = "$pin"
echo "deb [arch=arm64 signed-by=/work/cutefish.asc,$pin] $url trixie-nightly main" > /etc/apt/sources.list.d/cutefish.list
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
apt-get download cutefish-toolkit cutefish-framework
sha256sum ./*.deb | tee /out/sources/headers.sha256
for deb in ./*.deb; do dpkg-deb -x "$deb" /; done
ldconfig
# Build the Settings adapter against the same Cutefish toolkit as the shell.
# The guest still gets icons and translations from its signed nightly bundle.
(
  mkdir settings
  cd settings
  tar -xzf /out/sources/settings.tar.gz
  cp /out/sources/cutefish-settings.h src/luminux_android.h
  cp /out/sources/cutefish-request.h src/luminux_request.h
  python3 /out/sources/cutefish-settings.py
  cmake -S . -B build -G Ninja -DBUILD_TESTING=OFF -DCMAKE_INSTALL_PREFIX=/opt/luminux-cutefish/current/usr \
    -DCMAKE_CXX_COMPILER_LAUNCHER=ccache -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE='-O1 -DNDEBUG'
  cmake --build build -j4 --target cutefish-settings -- -k 3
  strip -o /out/guest/cutefish-settings build/cutefish-settings
  cp LICENSE /out/guest/SETTINGS-LICENSE
)
# Only adapt the Files client. Keep the matching services and translations
# in the signed guest bundle, with no new mount or device privileges.
(
  mkdir filemanager
  cd filemanager
  tar -xzf /out/sources/filemanager.tar.gz
  python3 /out/sources/cutefish-files.py
  cp /out/sources/cutefish-portal.h src/app/luminux_portal.h
  python3 /out/sources/cutefish-portal.py
  cmake -S . -B build -G Ninja -DBUILD_TESTING=OFF -DCMAKE_INSTALL_PREFIX=/opt/luminux-cutefish/current/usr \
    -DCMAKE_CXX_COMPILER_LAUNCHER=ccache -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE='-O1 -DNDEBUG'
  cmake --build build -j4 --target cutefish-filemanager -- -k 3
  strip -o /out/guest/cutefish-filemanager build/cutefish-filemanager
  cp LICENSE /out/guest/FILEMANAGER-LICENSE
)
# Exercise the session counters against the same headers as the native client.
(
  mkdir system-monitor
  cd system-monitor
  tar -xzf /out/sources/system-monitor.tar.gz
  cp /out/sources/cutefish-monitor.h src/luminux_monitor.h
  cp /out/sources/cutefish-request.h src/luminux_request.h
  python3 /out/sources/cutefish-monitor.py
  c++ -std=c++20 -Wall -Wextra -Werror -Isrc /out/sources/cutefish-monitor-test.cpp src/fileutil.cpp src/diskreader.cpp src/networkreader.cpp src/gpureader.cpp src/nvmlreader.cpp -ldl -o /work/check-monitor
  /work/check-monitor
  cmake -S . -B build -G Ninja -DBUILD_TESTING=OFF -DCMAKE_INSTALL_PREFIX=/opt/luminux-cutefish/current/usr \
    -DCMAKE_CXX_COMPILER_LAUNCHER=ccache -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE='-O1 -DNDEBUG'
  cmake --build build -j4 --target cutefish-system-monitor -- -k 3
  strip -o /out/guest/cutefish-system-monitor build/cutefish-system-monitor
  cp LICENSE /out/guest/MONITOR-LICENSE
)
tar -xzf /out/sources/compositor.tar.gz
cp /out/sources/cutefish-frame-check.xml protocols/luminux-frame-check.xml
cp /out/sources/cutefish-frame-check.h src/wayland/protocols/luminux_frame_check.h
# Ship just the 26.12 GtkMenuShell parser and the per-window client. The
# upstream module hides on registrar presence, before validating any actions.
(
  mkdir gtk3
  cd gtk3
  tar -xzf /out/sources/appmenu-gtk-module.tar.gz
  python3 /out/sources/cutefish-gtk3.py lib
  wayland-scanner client-header ../protocols/gtk-shell.xml gtk-shell-client.h
  wayland-scanner private-code ../protocols/gtk-shell.xml gtk-shell-code.c
  gcc -O2 -Wall -Werror /out/sources/cutefish-gtk3-controls-test.c $(pkg-config --cflags --libs glib-2.0) -o /work/check-controls
  /work/check-controls
  gcc -O2 -Wall -Werror -Wno-deprecated-declarations -shared -fPIC \
    -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 -I. -Ilib \
    /out/sources/cutefish-gtk3.c lib/*.c gtk-shell-code.c \
    $(pkg-config --cflags --libs gtk+-3.0 wayland-client gmodule-2.0) -o /out/guest/luminux-menu-gtk3.so
  cp LICENSE /out/guest/APPMENU-LICENSE
  cp /usr/share/common-licenses/GPL-3 /out/guest/APPMENU-GPL-3
)
cp /out/sources/cutefish-request.h src/shell/controlcenter/luminux_request.h
cp /out/sources/cutefish-app-id.h src/shell/common/luminux_app_id.h
g++ -std=c++20 -Wall -Wextra -Werror /out/sources/cutefish-app-id-test.cpp -o /work/check-app-id
/work/check-app-id
cp /out/sources/cutefish-host.cpp src/core/luminux_host.cpp
cp /out/sources/cutefish-host.h src/core/luminux_host.h
cp /out/sources/cutefish-direct.h src/core/cutefish-direct.h
protocols=/usr/share/wayland-protocols/stable
wayland-scanner client-header "$protocols/xdg-shell/xdg-shell.xml" src/core/luminux-xdg.h
wayland-scanner client-header "$protocols/viewporter/viewporter.xml" src/core/luminux-viewporter.h
python3 /out/sources/cutefish-adapter.py
patch -p1 --batch --forward --fuzz=0 -i /out/sources/cutefish-corners.patch
g++ -std=c++20 -Wall -Wextra -Werror -Isrc -I/usr/include/cutefish-toolkit-base \
  /out/sources/cutefish-corners-test.cpp src/wm/window_snap.cpp src/wm/work_area.cpp -lcutefish-toolkit-base -o /work/check-corners
/work/check-corners
python3 /out/sources/cutefish-artcraft.py
# Debian GTK 3 and 4 negotiate native Wayland frames with KDE's original
# server-decoration protocol. Use Cutefish's scanner and window manager.
echo 'c5f857734bb190dc9adfb65fb05550a6245f12af1a2be5eefd05be199805a68c  /out/sources/cutefish-decoration-kde.xml' | sha256sum -c -
cp /out/sources/cutefish-decoration-kde.xml protocols/kde-decoration.xml
cp /out/sources/cutefish-decoration-kde.h src/wayland/protocols/kde_decoration.h
cp /out/sources/cutefish-decoration-kde.cpp src/wayland/protocols/kde_decoration.cpp
patch -p1 --batch --forward --fuzz=0 -i /out/sources/cutefish-decoration-kde.patch
bash /out/sources/cutefish-qt.sh
g++ -std=c++20 -Wall -Wextra -Werror /out/sources/cutefish-menu-test.cpp -o /work/check-menu
/work/check-menu
python3 /out/sources/cutefish-desktop.py
python3 /out/sources/cutefish-lock.py
python3 /out/sources/cutefish-render.py
# Exercise the exact patched renderer. Only the test executable can inject
# a lost context. Neither it nor its linker options enter the guest bundle.
cat >> CMakeLists.txt <<'UPLOAD_TEST'

add_executable(luminux-check-upload EXCLUDE_FROM_ALL /out/sources/cutefish-upload-test.cpp)
target_link_libraries(luminux-check-upload PRIVATE cutefish-render)
target_link_options(luminux-check-upload PRIVATE -Wl,--wrap=glGetError)
target_compile_options(luminux-check-upload PRIVATE -UNDEBUG)
UPLOAD_TEST
cmake -S . -B build -G Ninja -DCMAKE_INSTALL_PREFIX=/opt/luminux-cutefish/current/usr \
 -DCMAKE_CXX_COMPILER_LAUNCHER=ccache -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE='-O1 -DNDEBUG'
ninja -C build -j4 -k 8 CMakeFiles/cutefish-compositor.dir/src/core/luminux_host.cpp.o CMakeFiles/cutefish-compositor.dir/src/core/compositor_shell.cpp.o
cmake --build build -j4 --target luminux-check-upload cutefish-compositor -- -k 8
timeout 20 build/luminux-check-upload
result=0
timeout 20 build/luminux-check-upload lost || result=$?
test "$result" = 92
echo "Verified Cutefish texture upload recovery and context loss exit 92"
strip -o /out/guest/cutefish-compositor build/cutefish-compositor
cp LICENSE LICENSE.chromium LICENSE.sommelier LICENSE.apsl /out/guest/
g++ -std=c++17 -O2 -Wall -Werror -fvisibility=hidden -shared -fPIC \
  -Wl,-z,defs,-z,relro,-z,now,-z,nodelete,-z,max-page-size=16384 /out/sources/cutefish-reaper.cpp \
  $(pkg-config --cflags --libs gdk-x11-3.0 gio-2.0) -o /out/guest/reaper_luminux.so
cp /out/sources/cutefish-reaper-notices.txt /out/guest/LICENSE.reaper-menu
cp /out/sources/cutefish-menu-notices.txt /out/guest/LICENSE.appmenu
cat /out/sources/cutefish-decoration-license.txt /usr/share/common-licenses/LGPL-2.1 > /out/guest/LICENSE.kde-decoration
cd /out/guest
sha256sum cutefish-compositor cutefish-settings cutefish-filemanager cutefish-system-monitor \
  luminux-menu-gtk3.so luminux-menu-qt5.so luminux-menu-qt6.so luminux-audacity-ipc.so reaper_luminux.so luminux-client-gl luminux-client-vk APPMENU-LICENSE APPMENU-GPL-3 SETTINGS-LICENSE FILEMANAGER-LICENSE MONITOR-LICENSE LICENSE* > checksums
