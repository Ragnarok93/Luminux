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
export XDG_CURRENT_DESKTOP=LXQt XDG_SESSION_TYPE=x11 QT_QPA_PLATFORM=xcb
export QT_X11_NO_MITSHM=1 QT_QUICK_BACKEND=software QT_QPA_PLATFORMTHEME=lxqt
dbus-run-session -- /bin/sh -ec '
  openbox &
  pcmanfm-qt --desktop --profile=lxqt &
  qterminal &
  exec lxqt-panel
'
