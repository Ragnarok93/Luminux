#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
sudo apt-get update -qq
sudo apt-get install -qqy --no-install-recommends xvfb xauth xdotool scrot libgtk-3-dev dbus-x11 libasound2-plugins libpulse0 libjack-jackd2-0 pulseaudio pulseaudio-utils libgl1 libgl1-mesa-dri libxrandr2 libxinerama1 libxi6
base=https://www.reaper.fm
curl -fsSL --retry 3 --max-time 30 "$base/download.php?hashes=1" -o hashes
sed "s#<div#\n<div#g" hashes | grep -iE "aarch64|REAPER v7\." | head -15 || :
curl -fsSL --retry 3 --max-time 60 "$base/files/7.x/reaper786_linux_aarch64.tar.xz" -o release.tar.xz
echo '5b33b51db5dac1f74172b449eb765b9778df4dbdcb164d930a947d8cb3476656  release.tar.xz' | sha256sum -c -
tar -tvf release.tar.xz | sed -n '1,25p'
tar -xf release.tar.xz
cat reaper_linux_aarch64/readme-linux.txt
ls -la reaper_linux_aarch64{,/REAPER}
grep -i png reaper_linux_aarch64/install-reaper.sh | head -18 || :
find reaper_linux_aarch64 -iname '*license*' -o -name '*reaper*.png'
strings reaper_linux_aarch64/REAPER/reaper | grep -Ei 'pulse|jack_|alsa_|linux_audio|audiomode|audmode|audio_mode' |head -110 || :
python3 -I tools/check-reaper-store.py || :
export HOME=$PWD/home XDG_RUNTIME_DIR=$PWD/runtime GDK_BACKEND=x11 LUMINUX_CATALOG_INSTALL=1
mkdir -m700 "$HOME" "$XDG_RUNTIME_DIR"
pulseaudio --start --exit-idle-time=-1
pactl list short sinks
python3 -I app/src/main/assets/reaper_store.py install || true
python3 -I app/src/main/assets/reaper_store.py status
strings reaper_linux_aarch64/REAPER/reaper | grep -iE "audioconfig|audiodev|audiomode|reaper.ini" | head -24 || :
g++ -std=c++17 -O2 -Wall -Werror -fvisibility=hidden -shared -fPIC -Wl,-z,defs,-z,relro,-z,now,-z,nodelete,-z,max-page-size=16384 ci/cutefish-reaper.cpp $(pkg-config --cflags --libs gdk-x11-3.0 gio-2.0) -o reaper_luminux.so || :
for i in 3 2 1 4; do
  export XDG_CONFIG_HOME="$HOME/.cfg$i"
  conf="$XDG_CONFIG_HOME/REAPER"
  mkdir -p "$conf"
  printf '[reaper]\nlinux_audio_mode=%s\nlinux_audio_nch_in=0\nlinux_audio_nch_out=2\nlinux_audio_srate=48000\nlinux_audio_bsize=512\nlinux_audio_bufs=4\nlinux_audio_bits=32\nlinux_audio_srateor=1\n' "$i" > "$conf/reaper.ini"
  export mode=$i
  mkdir -p "$conf/UserPlugins"; cp reaper_luminux.so "$conf/UserPlugins/" || :
  LUMINUX_REAPER_MENU=1 LUMINUX_MENU_TRACE=1 dbus-run-session -- xvfb-run -a -s '-screen 0 1440x900x24' bash -c '
  echo "Trying audio $mode"
  reaper_linux_aarch64/REAPER/reaper -cfgfile "$XDG_CONFIG_HOME/REAPER/reaper.ini" -newinst -nosplash >out 2>err &
  pid=$!
  sleep 5
  cat out err | tail -10
  grep -E "libgdk-|libgtk-|libjack|libpulse" /proc/$pid/maps | cut -c74- | sort -u
  xdotool search --onlyvisible --name "." getwindowname %@
  pactl list short sink-inputs
  scrot "mode$mode.png"
  find "$HOME" -name "reaper.ini" -print; kill "$pid"
  '
done
