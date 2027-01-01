#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline transport checks against the pinned upstream Cutefish menu server.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
compositor=${1:?Expected a Cutefish compositor checkout}
toolkit=${2:?Expected a Cutefish toolkit checkout}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git -C "$compositor" archive 1140e1204f21f9ba75d1221a5c87db1da2d8cf66 \
    protocols/cutefish-main-menu-v1.xml src/wayland/protocols/main_menu.{cpp,h} \
    src/wayland/server_util.h src/compositor/{menu_model,surface_observer}.h |
    tar -C "$tmp" -xf -
git -C "$toolkit" archive 31f4cffa84c705301e5f71c98a203b3bf4607a87 \
    src/base/{geometry,signal}.h src/ui/bitmap.h | tar -C "$tmp" -xf -
cd "$tmp"
git apply --include=src/wayland/protocols/main_menu.cpp --include=src/compositor/menu_model.h \
    "$here/../cutefish-menu.patch"
# Supply only the hardware, seat and window host. The Wayland server,
# main menu implementation, menu model and signals all come from upstream.
for header in compositor/surface input/seat wayland/protocols/{wl_seat,xdg_shell} wayland/serial_tracker; do
    mkdir -p "host/$(dirname "$header")"
    printf '#include "host.h"\n' >"host/$header.h"
done
xml=protocols/cutefish-main-menu-v1.xml
wayland-scanner server-header "$xml" cutefish-main-menu-v1-server-protocol.h
wayland-scanner client-header "$xml" protocol.h
wayland-scanner private-code "$xml" protocol.c
cc -std=gnu11 -Wall -Werror -O2 -I. -c protocol.c "$here/test.c"
c++ -std=c++20 -Wall -Werror -O2 -I. -Ihost -I"$here" -Isrc \
    -c src/wayland/protocols/main_menu.cpp "$here/server.cpp"
c++ -pthread -o transport test.o protocol.o main_menu.o server.o -lwayland-server -lwayland-client
timeout 15 ./transport
