set -eu
export HOME=/home/luminux USER=luminux LOGNAME=luminux XDG_RUNTIME_DIR=/tmp/runtime
export DISPLAY=:81 XAUTHORITY=/tmp/auth
mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
umask 077
touch "$XAUTHORITY"
cookie=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
test "${#cookie}" -eq 32
xauth add "$DISPLAY" . "$cookie"
# The host app binds a unique private directory at /tmp for this session.
Xvnc "$DISPLAY" -auth "$XAUTHORITY" -geometry 1280x720 -depth 24 -nolisten tcp \
  -rfbport -1 -rfbunixpath /tmp/screen -rfbunixmode 0600 -SecurityTypes None \
  -AcceptCutText=0 -SendCutText=0 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
for tick in $(seq 1 40); do
  if [ -S /tmp/screen ]; then break; fi
  kill -0 "$server"
  sleep .25
done
test -S /tmp/screen
mkdir -p /tmp/.ICE-unix
export XDG_CURRENT_DESKTOP=XFCE
dbus-run-session -- /bin/sh -ec '
  xterm -geometry 80x24+64+72 -bg "#171624" -fg white -title Luminux &
  exec xfce4-session
'
