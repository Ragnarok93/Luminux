#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Compile against the older of the two supported glibc ABIs. Use Ubuntu's
# scanner and libwayland together, even when generating newer protocol XML.
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 -q update
apt-get -o Acquire::Retries=3 -qy install --no-install-recommends \
  build-essential linux-libc-dev pkg-config ninja-build ccache bison flex patch xz-utils \
  python3 python3-mako python3-packaging python3-yaml python3-ply python3-pycparser \
  glslang-tools libelf-dev libexpat1-dev zlib1g-dev libdrm-dev libwayland-dev libwayland-bin \
  libx11-dev libx11-xcb-dev libxcb1-dev libxcb-dri3-dev libxcb-glx0-dev libxcb-randr0-dev \
  libxcb-shm0-dev libxcb-sync-dev libxcb-present-dev libxcb-xfixes0-dev libxfixes-dev \
  libxxf86vm-dev libxrandr-dev libxshmfence-dev
dpkg-query -W > /out/sources/packages.txt
mkdir -p /opt/meson /opt/protocols
tar xzf /out/sources/meson.tar.gz -C /opt/meson
ln -s /opt/meson/meson.py /usr/local/bin/meson
meson --version
tar xJf /out/sources/wayland-protocols.tar.xz --strip-components=1 -C /opt/protocols
meson setup /opt/protocol-build /opt/protocols --prefix=/usr -Dtests=false
meson install -C /opt/protocol-build
pkg-config --atleast-version=1.41 wayland-protocols
export LDFLAGS='-Wl,-z,max-page-size=16384'
# Share the exact Mesa flags, patch to static libdrm, notices and output
# validation with Alpine. The preceding apk setup is specific to musl.
recipe=/out/sources/mesa.sh
test "$(grep -c '^export CCACHE_DIR=' "$recipe")" = 1
sed -n '/^export CCACHE_DIR=/,$p' "$recipe" > /opt/build-mesa.sh
exec /bin/sh -e /opt/build-mesa.sh
