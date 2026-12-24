#!/bin/sh
# Build TigerVNC 1.16.2 and Xorg 21.1.22 for Alpine ARM64.
# Adapted from Alpine aports c5f2929ab039cf01fdc05ca8f723f576b7086c1c
# community/tigervnc (Patrycja Rosa). Enable DRI3 for Luminux.
set -eu
test "$(uname -m)" = aarch64
apk add --no-cache build-base autoconf automake ffmpeg-dev font-util-dev libepoxy-dev \
  libpciaccess-dev libtool libx11-dev libxau-dev libxcb-dev libxcvt-dev libxdmcp-dev \
  libxext-dev libxfont2-dev libxkbfile-dev libxshmfence-dev mesa-dev nettle-dev \
  pixman-dev xcb-util-dev xcb-util-image-dev xcb-util-keysyms-dev xcb-util-renderutil-dev \
  xcb-util-wm-dev xkbcomp-dev xorgproto xtrans cmake fltk-dev gettext-dev gnutls-dev \
  libintl libjpeg-turbo-dev libxrandr-dev libxtst-dev linux-pam-dev samurai libdrm-dev \
  xz patch
apk info -v | sort > /out/sources/build-packages.txt
mkdir /build
cd /build
tar xzf /out/sources/tigervnc.tar.gz --strip-components=1
tar xJf /out/sources/xorg.tar.xz --strip-components=1 -C unix/xserver
# TigerVNC's Present clock uses FrameRate but its initial RandR modeline
# normally advertises 60 Hz even on a high-refresh display.
file=unix/xserver/hw/vnc/xvnc.c
sed -i '
  /memset(&modeInfo, 0, sizeof(modeInfo));/a\
    char *fps = vncGetParam("FrameRate");\
    int hz = fps ? atoi(fps) : 60;\
    free(fps);\
    if (hz < 1 || hz > 500) hz = 60;
  s/width, height, 60\.0, false, false/width, height, hz, false, false/
  s/height \* 60);/height * hz);/
' "$file"
grep -F 'libxcvt_gen_mode_info(width, height, hz,' "$file"
grep -F 'height * hz);' "$file"
(cd unix/xserver && patch -p1 < ../../unix/xserver21.patch)
cmake -B . -G Ninja -DCMAKE_INSTALL_PREFIX=/usr -DCMAKE_INSTALL_LIBDIR=lib \
  -DBUILD_SHARED_LIBS=ON -DCMAKE_BUILD_TYPE=MinSizeRel -DINSTALL_SYSTEMD_UNITS=OFF
cmake --build . --parallel 4
cd unix/xserver
autoreconf -fi
export CFLAGS="-Os -fPIC" CXXFLAGS="-Os -fPIC" LDFLAGS="-Wl,-z,lazy"
./configure --prefix=/usr --disable-config-hal --disable-config-udev --disable-dmx \
  --disable-dri --disable-dri2 --enable-dri3 --enable-present --disable-kdrive \
  --disable-static --disable-xephyr --disable-xinerama --disable-xnest --disable-xorg \
  --disable-xvfb --disable-xwin --enable-glx --disable-unit-tests --with-pic \
  --with-default-font-path=/usr/share/fonts/misc,/usr/share/fonts/TTF \
  --with-serverconfig-path=/usr/lib/xorg --with-xkb-bin-directory=/usr/bin \
  --with-xkb-output=/var/lib/xkb --with-xkb-path=/usr/share/X11/xkb --without-dtrace
make -j4 TIGERVNC_SRCDIR=/build
install -Dm755 hw/vnc/Xvnc /out/guest/Xvnc
strip /out/guest/Xvnc
/out/guest/Xvnc -help > /tmp/help 2>&1 || true
grep -i rendernode /tmp/help
cp /build/LICENCE.TXT /out/guest/TigerVNC-LICENSE.txt
cp COPYING /out/guest/Xorg-COPYING.txt
cd /out/guest
sha256sum Xvnc > Xvnc.sha256
