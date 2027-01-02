#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
version=25.0.7-2+deb13u1
echo "deb-src http://deb.debian.org/debian trixie main" >/etc/apt/sources.list.d/mesa-src.list
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update -qq
apt-get -o Acquire::Retries=3 install -y -qq --no-install-recommends build-essential dpkg-dev python3-mako python3-yaml \
 python3-packaging python3-ply python3-pycparser bison flex meson ninja-build pkg-config libglvnd-dev libvulkan-dev \
 libexpat1-dev libdrm-dev libelf-dev zlib1g-dev libzstd-dev libwayland-dev libwayland-egl-backend-dev wayland-protocols libwayland-bin \
 libx11-dev libx11-xcb-dev libxcb1-dev libxcb-dri2-0-dev libxcb-dri3-dev libxcb-glx0-dev libxcb-present-dev \
 libxcb-shm0-dev libxcb-sync-dev libxcb-xfixes0-dev libxcb-randr0-dev libxshmfence-dev libxext-dev libxfixes-dev libxrandr-dev libxxf86vm-dev
cd /out/sources
# APT authenticates the exact source revision and its hashes via the signed archive.
apt-get -o Acquire::Retries=3 source --download-only "mesa=$version"
sha256sum mesa_* > upstream.sha256
dpkg-query -W > packages.txt
dpkg-source -x "mesa_${version}.dsc" /mesa
cd /mesa
python3 /out/sources/wayland-egl.py
export LDFLAGS='-Wl,-z,max-page-size=16384,-z,now,-z,relro'
meson setup build --wrap-mode=nofallback --buildtype=release -Doptimization=2 -Db_ndebug=true \
 -Dplatforms=wayland,x11 -Dglvnd=enabled -Dglvnd-vendor-name=luminux -Degl=enabled -Dglx=disabled \
 -Dgallium-drivers=zink -Dvulkan-drivers= -Dllvm=disabled -Dgbm=disabled -Dvideo-codecs= \
 -Dgallium-va=disabled -Dgallium-vdpau=disabled -Dgallium-xa=disabled -Dlibunwind=disabled -Dlmsensors=disabled
ninja -C build -j4 src/egl/libEGL_luminux.so.0.0.0 > /tmp/ninja.log || { tail -70 /tmp/ninja.log; exit 1; }
strip -o /out/guest/libEGL_luminux.so.0 build/src/egl/libEGL_luminux.so.0.0.0
strip -o /out/guest/libgallium-luminux.so build/src/gallium/targets/dri/libgallium-luminux.so
cp debian/copyright /out/guest/EGL-COPYRIGHT
cd /out/guest
readelf -d libEGL_luminux.so.0 | grep -F '[libgallium-luminux.so]'
# Verify the two libraries together with the build tree out of reach.
mv /mesa/build /mesa/retired
python3 -c 'import ctypes; ctypes.CDLL("./libEGL_luminux.so.0").__egl_Main'
sha256sum lib* EGL-COPYRIGHT > egl.sha256
