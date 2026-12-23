set -eu
geometry=${geometry:-1280x720}
case "$geometry" in 1280x720|1600x900|1920x1080) ;; *) exit 64 ;; esac
export HOME=/home/luminux USER=luminux LOGNAME=luminux XDG_RUNTIME_DIR=/tmp/runtime
export DISPLAY=:81 XAUTHORITY=/tmp/auth
mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
umask 077
mkdir -p /tmp/.X11-unix
touch "$XAUTHORITY"
cookie=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
test "${#cookie}" -eq 32
xauth add "$DISPLAY" . "$cookie"
# The host app binds a unique private directory at /tmp for this session.
Xvnc "$DISPLAY" -auth "$XAUTHORITY" -geometry "$geometry" -depth 24 -extension MIT-SHM -nolisten tcp \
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
export SHELL=/bin/sh XDG_MENU_PREFIX=lxqt- XDG_CONFIG_DIRS=/etc/xdg XDG_DATA_DIRS=/usr/local/share:/usr/share
cd "$HOME"
mkdir -p .config/lxqt .config/pcmanfm-qt/lxqt Desktop
if [ ! -e .config/lxqt/lxqt.conf ]; then
  printf '%s\n' '[General]' 'icon_theme=breeze' 'theme=dark' 'style=Fusion' > .config/lxqt/lxqt.conf
fi
if [ ! -e .config/pcmanfm-qt/lxqt/settings.conf ]; then
  cat > .config/luminux.svg <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">
<defs>
<linearGradient id="sky" x2="0" y2="1">
<stop stop-color="#37307c"/><stop offset=".36" stop-color="#8267d7"/><stop offset=".65" stop-color="#ffb19f"/><stop offset="1" stop-color="#362760"/>
</linearGradient>
</defs>
<rect width="1280" height="720" fill="url(#sky)"/>
<circle cx="989" cy="236" r="81" fill="#ffebce"/>
<path fill="#9a67b6" d="M0 189L141 310L191 292L350 381L559 256L751 395L916 315L1044 374L1212 274L1280 310V460H0Z"/>
<path fill="#614596" d="M0 219L96 258L158 350L265 307L501 446L759 316L905 398L1070 323L1144 368L1280 263V460H0Z"/>
<path fill="#44347d" d="M0 289L173 376L259 356L473 452L606 403L823 450L968 412L1050 432L1280 333V460H0Z"/>
<path fill="#292255" d="M0 310L297 487L638 548L893 612L1123 474L1280 390V720H0Z"/>
<path fill="#191736" d="M0 419L225 487L355 582L773 677L1058 609L1280 473V720H0Z"/>
</svg>
SVG
  printf '%s\n' '[Desktop]' 'WallpaperMode=stretch' "Wallpaper=$HOME/.config/luminux.svg" 'BgColor=#37307c' > .config/pcmanfm-qt/lxqt/settings.conf
fi
dbus-run-session -- /bin/sh -ec '
  openbox &
  pcmanfm-qt --desktop --profile=lxqt &
  qterminal &
  exec lxqt-panel
'
