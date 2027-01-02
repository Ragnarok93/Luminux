#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
sudo apt-get update -qq
sudo apt-get install -qqy --no-install-recommends xvfb xauth xdotool scrot libgtk-3-0t64 libasound2-plugins libpulse0 libjack-jackd2-0 pulseaudio pulseaudio-utils libgl1 libgl1-mesa-dri libxrandr2 libxinerama1 libxi6
base=https://www.reaper.fm
curl -fsSL --retry 3 --max-time 30 "$base/download.php?hashes=1" -o hashes
sed "s#<div#\n<div#g" hashes | grep -iE "aarch64|REAPER v7\." | head -15 || :
curl -fsSL --retry 3 --max-time 60 "$base/files/7.x/reaper786_linux_aarch64.tar.xz" -o release.tar.xz
echo '5b33b51db5dac1f74172b449eb765b9778df4dbdcb164d930a947d8cb3476656  release.tar.xz' | sha256sum -c -
tar -tvf release.tar.xz | sed -n '1,25p'
tar -xf release.tar.xz
cat reaper_linux_aarch64/readme-linux.txt
ls -la reaper_linux_aarch64{,/REAPER}
find reaper_linux_aarch64 -iname '*license*' -o -name '*reaper*.png'
strings reaper_linux_aarch64/REAPER/reaper | grep -Ei 'pulse|jack_|alsa_|linux_audio|audiomode|audmode|audio_mode' |head -110 || :
export HOME=$PWD/home XDG_RUNTIME_DIR=$PWD/runtime GDK_BACKEND=x11 LUMINUX_CATALOG_INSTALL=1
mkdir -m700 "$HOME" "$XDG_RUNTIME_DIR"
pulseaudio --start --exit-idle-time=-1
pactl list short sinks
python3 -I app/src/main/assets/reaper_store.py install || true
python3 -I app/src/main/assets/reaper_store.py status
xvfb-run -a -s '-screen 0 1440x900x24' bash -c '
reaper_linux_aarch64/REAPER/reaper -newinst -nosplash >out 2>err &
pid=$!
sleep 10
cat out err | tail -24
grep -E "libgdk-|libgtk-|libjack|libpulse" /proc/$pid/maps | cut -c74- | sort -u
xdotool search --onlyvisible --name "." getwindowname %@
scrot start.png
find "$HOME" -iname "*.ini" -exec grep -Ei "alsa|jack|audio|midi|sample|driver|pulse" {} \; |head -48
kill "$pid"
'
