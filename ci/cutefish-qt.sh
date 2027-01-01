#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run in the extracted compositor tree. QPA private headers are build-only.
set -euo pipefail
mkdir luminux-qt
cd luminux-qt
cp /out/sources/cutefish-qt.cpp .
printf '%s\n' '{"Keys":["luminux"]}' > luminux.json
wayland-scanner client-header ../protocols/appmenu.xml appmenu.h
wayland-scanner private-code ../protocols/appmenu.xml appmenu.c
gcc -fPIC -O2 -c appmenu.c -o appmenu.o
for major in 5 6; do
  gui=Qt${major}Gui
  qt=$(pkg-config --modversion "$gui")
  include=$(pkg-config --variable=includedir "$gui")/QtGui/$qt/QtGui
  moc=/usr/lib/qt5/bin/moc
  if [ "$major" = 6 ]; then moc=/usr/lib/qt6/libexec/moc; fi
  "$moc" -I"$include" $(pkg-config --cflags "$gui") cutefish-qt.cpp -o cutefish-qt.moc
  g++ -std=c++17 -shared -fPIC -O2 -Wall -Werror -I"$include" \
    -Wl,-z,defs,-z,relro,-z,now,-z,max-page-size=16384 -s cutefish-qt.cpp appmenu.o \
    $(pkg-config --cflags --libs "Qt${major}Widgets" "Qt${major}DBus" wayland-client) \
    -o "/out/guest/luminux-menu-qt$major.so"
done
