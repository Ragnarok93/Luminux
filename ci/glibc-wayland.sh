#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Build the existing capture client against Debian 13's ARM64 ABI.
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 -q update
apt-get -o Acquire::Retries=3 -qy install --no-install-recommends \
  build-essential libwayland-dev libwayland-bin libxkbcommon-dev libgbm-dev wayland-protocols
mkdir /work
cd /work
dpkg-query -W > /out/sources/wayland-packages.txt
tar xzf /out/sources/protocols.tar.gz --strip-components=2 wayvnc-0.10.0/protocols
for protocol in ext-image-capture-source ext-image-copy-capture ext-foreign-toplevel-list; do
  cp "/usr/share/wayland-protocols/staging/$protocol/$protocol-v1.xml" .
done
cp /usr/share/wayland-protocols/stable/linux-dmabuf/linux-dmabuf-v1.xml .
cp ext-*.xml linux-dmabuf-v1.xml /out/sources/
: > /out/guest/Wayland-protocols.txt
for protocol in wlr-screencopy-unstable-v1 wlr-virtual-pointer-unstable-v1 virtual-keyboard-unstable-v1 \
  ext-image-capture-source-v1 ext-image-copy-capture-v1 ext-foreign-toplevel-list-v1 linux-dmabuf-v1; do
  sed -n '/<copyright>/,/<\/copyright>/p' "$protocol.xml" >> /out/guest/Wayland-protocols.txt
  wayland-scanner client-header "$protocol.xml" "$protocol.h"
  wayland-scanner private-code "$protocol.xml" "$protocol.c"
done
cc -O2 -Wall -Werror -I. -Wl,-z,max-page-size=16384,-z,relro,-z,now \
  /out/sources/wayland.c ./*.c -lwayland-client -lxkbcommon -lgbm -o /out/guest/luminux-wl
cd /out/guest
strip luminux-wl
sha256sum luminux-wl > luminux-wl.sha256
