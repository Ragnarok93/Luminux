#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
sudo apt-get update -qq
sudo apt-get install -qqy --no-install-recommends weston libgtk-3-0t64 libasound2-plugins libpulse0 libjack-jackd2-0 pulseaudio pulseaudio-utils libgl1 libgl1-mesa-dri libxrandr2 libxinerama1 libxi6
base=https://www.reaper.fm
curl -fsSL --retry 3 --max-time 30 "$base/download.php?hashes=1" -o hashes
grep -C5 -i aarch64 hashes | cut -c1-800
curl -fsSL --retry 3 --max-time 60 "$base/files/7.x/reaper786_linux_aarch64.tar.xz" -o release.tar.xz
echo '5b33b51db5dac1f74172b449eb765b9778df4dbdcb164d930a947d8cb3476656  release.tar.xz' | sha256sum -c -
tar -tvf release.tar.xz | sed -n '1,25p'
tar -xf release.tar.xz
cd reaper_linux_aarch64
ls -la REAPER
grep -inE 'wayland|jack|alsa|pulse|libSwell|GDK' README* || :
readelf -d REAPER/{reaper,libSwell.so} | grep NEEDED
nm -D REAPER/libSwell.so | grep -E 'SWELL|gdk_(x11|wayland)|wl_' | head -80 || :
strings REAPER/libSwell.so | grep -iE 'wayland|X11|swell.ini' |head -45 || :
export HOME=$PWD/home XDG_RUNTIME_DIR=$PWD/runtime WAYLAND_DISPLAY=wayland-1 GDK_BACKEND=wayland
mkdir -m700 "$HOME" "$XDG_RUNTIME_DIR"
unset DISPLAY
pulseaudio --start --exit-idle-time=-1
pactl list short sinks
weston --backend=headless --use-pixman --width=1280 --height=800 --socket="$WAYLAND_DISPLAY" --no-config >/tmp/wlog 2>&1 &
wm=$!
trap 'kill "$wm" || true' EXIT
sleep 2
tail -10 /tmp/wlog
export WAYLAND_DEBUG=client
timeout -k 2 16 REAPER/reaper -newinst -nosplash >out 2>err || echo "status $?"
grep -vE '^\[|^ *\[' err |head -25 || :
grep -E 'set_title|set_app_id|error\(' err |head -35 || :
find "$HOME" -iname 'reaper.ini' -exec grep -Ei 'alsa|jack|audio|midi|sample|driver' {} \;
find "$HOME" -iname '*swell*' -exec head -45 {} \;
