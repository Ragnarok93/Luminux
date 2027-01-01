#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Isolated comparison. Nothing installed here is packaged with the desktop.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
test "$(dpkg --print-architecture)" = arm64
apt-get update -qq
apt-get install -y -qq --no-install-recommends build-essential meson ninja-build pkg-config gettext \
  libgtk-3-dev libgtk-4-dev gir1.2-gtk-3.0-dev gir1.2-gtk-4.0-dev libwayland-dev wayland-protocols \
  valac gobject-introspection libgirepository1.0-dev python3-gi xvfb xauth dbus-x11 labwc \
  libgl1-mesa-dri xwayland fonts-dejavu-core appmenu-gtk3-module
dpkg-query -W appmenu-gtk3-module libappmenu-gtk3-parser0 libgtk-4-1
ldd /usr/lib/aarch64-linux-gnu/gtk-3.0/modules/libappmenu-gtk-module.so
mkdir /work
cd /work
cp -r /checks/vala/subprojects/{appmenu-gtk-module,appmenu-glib-translator} .
meson setup translator appmenu-glib-translator --prefix=/usr/local --libdir=lib --wrap-mode=nodownload
meson install -C translator
export PKG_CONFIG_PATH=/usr/local/lib/pkgconfig LD_LIBRARY_PATH=/usr/local/lib
meson setup module appmenu-gtk-module --wrap-mode=nodownload -Dgtk=3,4 -Dwayland=true -Dtests=true
meson compile -C module
# The GIR test sets both search paths to module/lib. Include the standalone
# translator in that private build directory without changing system paths.
ln -s /usr/local/lib/girepository-1.0/AppmenuGLibTranslator-26.12.typelib module/lib/
ln -s /usr/local/lib/libappmenu-glib-translator.so* module/lib/
useradd -m tester
chown -R tester:tester /work
runuser -u tester -- env LD_LIBRARY_PATH=/usr/local/lib XDG_RUNTIME_DIR=/home/tester \
    GTK_A11Y=none NO_AT_BRIDGE=1 GSK_RENDERER=cairo dbus-run-session -- bash -ec '
  chmod 700 "$XDG_RUNTIME_DIR"
  WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1 WLR_RENDERER=pixman labwc &
  pid=$!
  trap "kill $pid || true" EXIT
  for n in {1..100}; do
    for socket in "$XDG_RUNTIME_DIR"/wayland-*; do
      if test -S "$socket"; then export WAYLAND_DISPLAY="${socket##*/}"; break 2; fi
    done
    sleep .1
  done
  test -n "$WAYLAND_DISPLAY"
  result=0
  GDK_BACKEND=wayland meson test -C module --no-rebuild --num-processes 1 --print-errorlogs || result=1
  GDK_BACKEND=x11 xvfb-run -a meson test -C module --no-rebuild --num-processes 1 --print-errorlogs || result=1
  exit "$result"
'
