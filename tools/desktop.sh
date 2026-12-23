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
# Use private local sockets only. Android supplies either a fixed render node
# name or a software request, never guest-provided command line options.
gpu=${gpu:-off}
audio=${audio:-on}
reason=disabled
node=
case "$gpu" in
  off) ;;
  auto)
    reason=no-node
    for candidate in /dev/dri/renderD128 /dev/dri/renderD129; do
      if [ -c "$candidate" ] && [ -r "$candidate" ] && [ -w "$candidate" ]; then
        node=$candidate
        break
      fi
    done
    ;;
  *) exit 64 ;;
esac
xserver=Xvnc
if [ "$gpu" = auto ] && [ -x /tmp/Xvnc ] && /tmp/Xvnc -help 2>&1 | grep -qi -- '-rendernode'; then
  xserver=/tmp/Xvnc
  echo "DRI3-capable Xvnc loaded"
fi
if [ -n "$node" ]; then
  if ! command -v glxinfo >/dev/null; then
    node=; reason=no-tools
  elif ! "$xserver" -help 2>&1 | grep -qi -- '-rendernode'; then
    node=; reason=no-dri3
  fi
fi

start_server() {
  "$xserver" "$DISPLAY" -auth "$XAUTHORITY" -geometry "$geometry" -depth 24 -extension MIT-SHM -nolisten tcp \
    -rfbport -1 -rfbunixpath /tmp/screen -rfbunixmode 0600 -SecurityTypes None \
    -AcceptCutText=0 -SendCutText=0 "$@" &
  server=$!
  for tick in $(seq 1 60); do
    if [ -S /tmp/screen ]; then return 0; fi
    kill -0 "$server" 2>/dev/null || return 1
    sleep .25
  done
  return 1
}
stop_server() {
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
}
probe_gl() {
  if command -v glxinfo >/dev/null; then
    timeout 12 glxinfo -B >/tmp/gl.txt 2>&1 || true
    cat /tmp/gl.txt
    renderer=$(sed -n 's/^OpenGL renderer string: //p' /tmp/gl.txt | head -n1 | cut -c1-150)
  else
    renderer=
  fi
}
trap 'stop_server' EXIT
if [ -n "$node" ]; then
  reason=driver
  if start_server -rendernode "$node"; then
    probe_gl
    if [ -n "$renderer" ] && grep -qi 'Accelerated: yes' /tmp/gl.txt &&
        grep -q '^direct rendering: Yes' /tmp/gl.txt &&
        ! echo "$renderer" | grep -Eqi 'llvmpipe|softpipe|swrast|swiftshader|software'; then
      reason=accelerated
    fi
  fi
  if [ "$reason" != accelerated ]; then
    stop_server
    xserver=Xvnc
    rm -f /tmp/screen
    node=
  fi
fi
if [ -z "$node" ]; then
  export LIBGL_ALWAYS_SOFTWARE=1
  if [ "$xserver" = /tmp/Xvnc ]; then
    if ! start_server -rendernode ""; then
      stop_server
      rm -f /tmp/screen
      xserver=Xvnc
      start_server || exit 1
    fi
  else
    start_server || exit 1
  fi
  probe_gl
fi
# A driver must create a device, draw and present through this exact X server.
# Select only a session-private Linux ICD, never a Bionic library from an Android ZIP.
vk_status=missing
vk_device=
vk_choice=${vk_choice:-none}
unset VK_DRIVER_FILES VK_ICD_FILENAMES VK_ADD_DRIVER_FILES
probe_vk() {
  export VK_DRIVER_FILES="$1" VK_ICD_FILENAMES="$1"
  if ! timeout -k 2 12 vkcube --wsi xcb --width 128 --height 128 --c 4 --suppress_popups > /tmp/cube.log 2>&1; then
    head -c 1024 /tmp/cube.log
    return 1
  fi
  vk_device=$(sed -n 's/^Selected GPU [0-9]*: //p' /tmp/cube.log | head -n1 | cut -c1-150)
  [ -n "$vk_device" ]
}
if command -v vkcube >/dev/null; then
  vk_status=disabled
  if [ "$gpu" = auto ]; then
    vk_status=no-node
    case "$vk_choice" in
      adreno|xclipse)
        vk_status=driver
        if [ -s /tmp/guest-vk.json ] && [ -s /tmp/guest-vk.so ]; then
          # GPU rendering with X11 image copies works even when GLX fell back.
          export MESA_VK_WSI_DEBUG=sw
          if probe_vk /tmp/guest-vk.json &&
              echo "$vk_device" | grep -Eqi 'type: .*(integrated|discrete)' &&
              ! echo "$vk_device" | grep -Eqi 'llvmpipe|lavapipe|softpipe|swiftshader|software'; then
            vk_status=$vk_choice
          fi
        fi
        ;;
      none) ;;
      *) exit 64 ;;
    esac
  fi
  if [ "$vk_status" != adreno ] && [ "$vk_status" != xclipse ]; then
    unset MESA_VK_WSI_DEBUG
    vk_device=
    # LLVM's shader compiler can exceed the musl default thread stack. This
    # data-only ELF requests 2 MiB stacks at startup for software sessions.
    if [ -f /tmp/luminux-stack.so ]; then export LD_PRELOAD=/tmp/luminux-stack.so; fi
    # Restrict discovery to Lavapipe even if other ICDs were installed by the user.
    set -- /usr/share/vulkan/icd.d/lvp*.json
    if [ -f "$1" ] && probe_vk "$1" && echo "$vk_device" | grep -Eqi 'llvmpipe|lavapipe|type: .*cpu'; then
      vk_status=software-$vk_status
    else
      vk_status=unavailable
      vk_device=
      unset VK_DRIVER_FILES VK_ICD_FILENAMES LD_PRELOAD
    fi
  fi
fi
if [ -n "$vk_device" ] && mkfifo /tmp/test-vulkan; then
  (while true; do
    if read -r request < /tmp/test-vulkan && [ "$request" = draw ]; then
      # One demo at a time. A slow or disconnected viewer cannot leave it running.
      timeout -k 2 10 vkcube --wsi xcb --width 400 --height 400 --suppress_popups || true
    fi
  done) &
fi
echo "Luminux Vulkan: $vk_status $vk_device"
printf '%s\n%s\n%s\n%s\n%s\n' "$reason" "$renderer" "$xserver" "$vk_status" "$vk_device" > /tmp/graphics.tmp
mv /tmp/graphics.tmp /tmp/graphics
echo "Luminux renderer: $reason $renderer"

if [ "$audio" = on ] && command -v pulseaudio >/dev/null; then
  export PULSE_RUNTIME_PATH=/tmp/pulse PULSE_SERVER=unix:/tmp/pulse/native
  mkdir -p "$PULSE_RUNTIME_PATH"
  cat > /tmp/luminux.pa <<'PA'
.fail
load-module module-native-protocol-unix socket=/tmp/pulse/native
load-module module-pipe-sink sink_name=luminux file=/tmp/audio.pcm format=s16le rate=48000 channels=2
set-default-sink luminux
PA
  pulseaudio -n --file=/tmp/luminux.pa --daemonize=no --exit-idle-time=-1 \
    --disable-shm=yes --use-pid-file=no --log-target=stderr &
  if command -v paplay >/dev/null && mkfifo /tmp/test-audio; then
    (while true; do
      if read -r request < /tmp/test-audio && [ "$request" = play ]; then
        paplay /tmp/test.wav || echo "Audio test failed"
      fi
    done) &
  fi
fi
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
