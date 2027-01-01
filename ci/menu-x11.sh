#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# X11 transport probe. This exercises the real module, registrar and GtkMenu
# on a private session bus. The Wayland compositor's UI needs its own test.
set -euo pipefail
if [ "${1:-}" != session ]; then
  export DEBIAN_FRONTEND=noninteractive
  test "$(dpkg --print-architecture)" = arm64
  apt-get update -qq
  apt-get -y -qq --no-install-recommends install build-essential python3 pkg-config libicu-dev \
    libsystemd-dev libgtk-3-dev libwayland-dev libwayland-bin xvfb xauth dbus-x11 x11-utils \
    fonts-dejavu-core scrot l3afpad geany dbus-bin xdotool python3-pil
  dpkg-query -W l3afpad geany libgtk-3-0t64 libwayland-client0
  cp -r /checks/upstream /work
  cd /work
  python3 /checks/ci/cutefish-artcraft.py
  parser=/work/parser
  cp -r /checks/vala/subprojects/appmenu-gtk-module/lib "$parser"
  python3 /checks/ci/cutefish-gtk3.py "$parser"
  wayland-scanner client-header protocols/gtk-shell.xml gtk-shell-client.h
  wayland-scanner private-code protocols/gtk-shell.xml gtk-shell-code.c
  gcc -O2 -Wall -Werror -Wno-deprecated-declarations -shared -fPIC -Wl,-z,defs -I. -I"$parser" \
    /checks/ci/cutefish-gtk3.c "$parser"/*.c gtk-shell-code.c \
    $(pkg-config --cflags --libs gtk+-3.0 wayland-client gmodule-2.0) -o /work/luminux-menu-gtk3.so
  t=/checks/toolkit/src
  printf '%s\n' "$t"/base/{dbus,event_loop,strings,timer,logging,file}.cpp \
      src/shell/menubar/{gtk_menu,app_menu_registrar}.cpp /checks/ci/menu-x11.cpp | \
      xargs -n1 -P4 g++ -std=c++20 -ffunction-sections -fdata-sections -I"$t" -Isrc -c
  g++ ./*.o -Wl,--gc-sections -lsystemd -licuuc -o /work/importer
  useradd -m tester
  chown tester:tester /out
  exec runuser -u tester -- env XDG_RUNTIME_DIR=/home/tester LANG=C.UTF-8 NO_AT_BRIDGE=1 \
    GDK_BACKEND=x11 XDG_CURRENT_DESKTOP=Cutefish WAYLAND_DISPLAY=cutefish-0 \
    dbus-run-session -- xvfb-run -a -s '-screen 0 1280x800x24' /bin/bash "$0" session
fi
cd "$HOME"
chmod 700 "$HOME"
mkdir -m 700 luminux-menus
printf '[menus]\nautomatic=true\n' > luminux-menus/policy
GTK_MODULES=/work/luminux-menu-gtk3.so l3afpad > /out/editor.log 2>&1 &
editor=$!
cleanup() {
  kill "$editor" ${importer:+"$importer"} 2>/dev/null || true
  cat /out/*.log luminux-menus/*.event || true
}
trap cleanup EXIT
for n in {1..100}; do
  window=$(xwininfo -root -tree | awk '/Untitled/ && !found { print $1; found=1 }')
  [ -z "$window" ] || break
  sleep .1
done
test -n "$window"
sleep .3
scrot /out/01-original.png
start_importer() {
  /work/importer "$@" >> /out/import.log 2>&1 &
  importer=$!
  for n in {1..100}; do
    xprop -id "$window" _GTK_UNIQUE_BUS_NAME _GTK_MENUBAR_OBJECT_PATH _UNITY_OBJECT_PATH > props
    if [ "$(grep -c '/org/luminux/Menu/' props || true)" = 2 ]; then
      cat props
      cut -d'"' -f2 props > address.tmp
      mv address.tmp address
      return
    fi
    sleep .1
  done
  return 1
}
wait_for_report() {
  for n in {1..80}; do
    if grep -qFx "$1" luminux-menus/*.event 2>/dev/null; then return; fi
    sleep .1
  done
  echo "No $1 report"
  return 1
}
start_importer
wait_for_report imported
sleep .3
scrot /out/02-imported.png
touch exercise
for n in {1..80}; do
  if xwininfo -root -tree | grep -i '"Open' > dialog-title; then
    cat dialog-title
    sleep .3
    scrot /out/03-command.png
    xdotool windowfocus "$(awk 'NR==1 {print $1}' dialog-title)" key Escape
    wait_for_report activated
    touch dialog
    break
  fi
  sleep .1
done
test -e dialog
wait "$importer"
unset importer
wait_for_report withdrawn
sleep .3
scrot /out/04-withdrawn.png
kill -0 "$editor"
mv address address.old
rm exercise dialog
start_importer
if cmp -s address.old address; then echo "Stale menu address"; exit 1; fi
wait_for_report imported
sleep .3
scrot /out/05-recovered.png
python3 - <<'PY'
from PIL import Image
from pathlib import Path

# Xvfb has no window manager. The editor is at (0,0). Count the text ink
# away from the insertion caret in the top row of the actual framebuffer.
for path, visible in zip(sorted(Path("/out").glob("*.png")), [True, False, None, True, False], strict=True):
    if visible is None:
        continue
    image = Image.open(path).convert("L")
    dark = sum(image.getpixel((x, y)) < 130 for y in range(3, 21) for x in range(6, 250))
    print(path.name, "dark pixels", dark)
    assert dark > 100 if visible else dark < 10
PY
# This time the editor's own GTK accelerator must work. No command is
# issued by the importer, and the application's menu bar is still hidden.
xdotool windowfocus "$window" key ctrl+o
for n in {1..80}; do
  if xwininfo -root -tree | grep -i '"Open' > recovered-dialog; then
    echo "Native Ctrl+O opened a dialog after menu recovery"
    cat recovered-dialog
    break
  fi
  sleep .1
done
test -s recovered-dialog


# Exercise dynamic GMenu group replacement in an actual editor, using
# only a disposable Geany configuration in the Xvfb test account.
kill "$importer" "$editor"
wait "$importer" || true
wait "$editor" || true
unset importer
rm -f address exercise luminux-menus/*.event
mkdir -p geany-test/templates/files
printf '# Luminux template\n' > geany-test/templates/files/luminux0.py
printf '# Kept in Python group\n' > geany-test/templates/files/constant.py
printf 'Menu test\n' > document.txt
GTK_MODULES=/work/luminux-menu-gtk3.so geany -i -p -c "$HOME/geany-test" "$HOME/document.txt" > /out/geany.log 2>&1 &
editor=$!
stdbuf -oL dbus-monitor --session \
  "type='method_call',interface='org.gtk.Menus',member='End',path_namespace='/org/luminux/Menu'" > subscriptions &
monitor=$!
trap 'kill "$monitor" 2>/dev/null || true; cleanup' EXIT
for n in {1..100}; do
  window=$(xwininfo -root -tree | awk '/document.txt/ && /Geany/ && !found { print $1; found=1 }')
  [ -z "$window" ] || break
  sleep .1
done
test -n "$window"
start_importer --templates
wait_for_report imported
touch exercise
wait_for_report activated
touch activated
wait "$importer"
unset importer
test -e geany-test/templates/files/luminux2.py
echo "Verified two Tools > Reload Configuration actions and updated Python templates"
