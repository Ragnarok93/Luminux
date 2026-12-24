#!/bin/sh
set -eu
apk add --no-cache build-base wayland-dev wayland-libs-client libxkbcommon-dev
mkdir /work
cd /work
tar xzf /out/sources/protocols.tar.gz --strip-components=2 wayvnc-0.10.0/protocols
: > /out/guest/Wayland-protocols.txt
for protocol in wlr-screencopy-unstable-v1 wlr-virtual-pointer-unstable-v1 virtual-keyboard-unstable-v1; do
  sed -n '/<copyright>/,/<\/copyright>/p' "$protocol.xml" >> /out/guest/Wayland-protocols.txt
  wayland-scanner client-header "$protocol.xml" "$protocol.h"
  wayland-scanner private-code "$protocol.xml" "$protocol.c"
done
cc -O2 -Wall -Werror -I. /out/sources/wayland.c ./*.c -lwayland-client -lxkbcommon -o /out/guest/luminux-wl
cd /out/guest
strip luminux-wl
sha256sum Xvnc luminux-wl > Xvnc.sha256
