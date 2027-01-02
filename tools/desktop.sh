set -eu
profile=${profile:-alpine}
environment=${environment:-lxqt}
case "$profile" in
  alpine)
    grep -Eq '^ID=(alpine|"alpine")$' /etc/os-release &&
      grep -Eq '^VERSION_ID="?3[.]24([.][0-9]+)?"?$' /etc/os-release ;;
  debian)
    grep -Eq '^ID=(debian|"debian")$' /etc/os-release &&
      grep -Eq '^VERSION_ID=(13|"13")$' /etc/os-release ;;
  ubuntu)
    grep -Eq '^ID=(ubuntu|"ubuntu")$' /etc/os-release &&
      grep -Eq '^VERSION_ID=(24[.]04|"24[.]04")$' /etc/os-release ;;
  *) exit 64 ;;
esac || { echo "Desktop profile does not match the installed Linux release." >&2; exit 64; }
case "$profile:$environment:${wayland:-off}" in
  debian:cutefish:on|alpine:lxqt:on|debian:lxqt:on|*:lxqt:off|debian:xfce:off|ubuntu:xfce:off|debian:plasma:off|ubuntu:plasma:off) ;;
  *:cutefish:*) echo "Cutefish preview requires Debian 13 and Wayland." >&2; exit 64 ;;
  alpine:*) echo "Use LXQt on Alpine." >&2; exit 64 ;;
  *) echo "This desktop requires X11." >&2; exit 64 ;;
esac
geometry=${geometry:-1280x720}
valid_rate() {
  case "$1" in ''|*[!0-9]*|0*|????*) return 1 ;; esac
  [ "$1" -le 500 ]
}
refresh=${refresh:-60}
valid_rate "$refresh" || exit 64
case "$geometry" in 1280x720|1600x900|1920x1080) ;; *) exit 64 ;; esac
export HOME=/home/luminux USER=luminux LOGNAME=luminux XDG_RUNTIME_DIR=/tmp/runtime
# Never treat the old ~/Android document inbox as the phone's storage.
# A missing grant or failed optional chroot mount leaves the desktop usable.
unset LUMINUX_ANDROID_STORAGE
if [ "$profile:$environment:${LUMINUX_CATALOG_INSTALL:-0}:${android_files:-off}" = debian:cutefish:1:on ] &&
   [ -d /mnt/Android ] && [ ! -L /mnt/Android ] && [ -r /mnt/Android ] && [ -x /mnt/Android ]; then
  if [ "${LUMINUX_PIDS:-proot}" = proot ]; then
    if [ -n "${android_identity:-}" ] &&
       [ "$(stat -c '%d:%i' /mnt/Android 2>/dev/null || :)" = "$android_identity" ]; then
      export LUMINUX_ANDROID_STORAGE=1
    else
      echo "PRoot did not attach the selected Android storage." >&2
    fi
  elif [ "${LUMINUX_ANDROID_BOUND:-0}" = 1 ]; then
    export LUMINUX_ANDROID_STORAGE=1
  fi
fi
if [ "$profile" != alpine ]; then
  # Run under the PRoot account or chroot's mapped app UID. Keep HOME
  # stable when an image already supplied a user for UID 1000.
  USER=$(id -un)
  LOGNAME=$USER
fi
# Keep Qt, the panel and PulseAudio on the installed user's paths even
# when the calling environment supplies its own XDG directories.
export XDG_CONFIG_HOME="$HOME/.config" XDG_DATA_HOME="$HOME/.local/share" XDG_CACHE_HOME="$HOME/.cache"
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
wayland=${wayland:-off}
vk_choice=${vk_choice:-none}
cf_gpu_required=no
case "${native_cutefish:-off}:$gpu:${zink:-on}:$vk_choice" in
  on:auto:on:xclipse|on:auto:on:adreno|on:auto:on:none) cf_gpu_required=yes ;;
esac
# labwc returns its own status, even when the nested session failed. Use
# only fixed names in the private session directory to report the stage.
gpu_start_failed() {
  echo "Cutefish GPU check failed ($1). No software desktop was started." >&2
  mkdir "/tmp/cutefish-gpu-$1" || :
  exit "$1"
}
vk_wsi=xcb
vk_buffer=unknown
composition=${LUMINUX_COMPOSITION:-pixman}
# Use one environment, window size and WSI for both the four-frame
# preflight and the timed demo. Run in a child to preserve LXQt's GL setup.
cube_exec() {
  backend=$1
  shift
  unset GALLIUM_DRIVER MESA_LOADER_DRIVER_OVERRIDE LIBGL_KOPPER_DRI2 LIBGL_ALWAYS_SOFTWARE
  if [ "$backend" = wayland ]; then
    unset DISPLAY
    # RADV on Pixman needs CPU-visible images. Avoid importing wl_shm
    # allocations as Vulkan host memory on a hardware driver.
    if [ "$composition" != vulkan ] && [ "$vk_choice" = xclipse ] &&
        [ "${VK_DRIVER_FILES:-}" = /tmp/guest-vk.json ]; then
      # Keep outer display behavior independent of the nested probe.
      case "${WAYLAND_DISPLAY:-}:${MESA_VK_WSI_DEBUG:-}" in
        cutefish-0:noshm|cutefish-0:noshm,linear) ;;
        *) export MESA_VK_WSI_DEBUG=sw,noshm ;;
      esac
    fi
    side=384
    if [ "${WAYLAND_DISPLAY:-}" = cutefish-0 ]; then side=32; fi
  else
    side=400
    unset WAYLAND_DISPLAY
    if [ "$wayland" = on ] && [ "$vk_choice" = xclipse ] &&
        [ "${VK_DRIVER_FILES:-}" = /tmp/guest-vk.json ]; then
      export MESA_VK_WSI_DEBUG=sw
    fi
  fi
  # Only the four-frame startup probe uses a shorter timeout. Timed trials
  # can also have arguments when they select a swapchain present mode.
  if [ "${1:-}" = --c ]; then limit=8; else limit=10; fi
  if [ "$profile" = ubuntu ]; then
    # Ubuntu 24.04 ships Vulkan Tools 1.3.275 with a standalone XCB cube.
    exec timeout -k 2 "$limit" vkcube --width "$side" --height "$side" --suppress_popups "$@"
  fi
  exec timeout -k 2 "$limit" vkcube --wsi "$backend" --width "$side" --height "$side" --suppress_popups "$@"
}
# Isolate the probe to one backend. A Wayland probe can never open X.
probe_vk() {
  export VK_DRIVER_FILES="$1" VK_ICD_FILENAMES="$1"
  vk_device=
  vk_buffer=unknown
  if [ "$2" = wayland ]; then
    # Trace only this short, app-launched cube, never the desktop or user apps.
    if ! (export WAYLAND_DEBUG=client; cube_exec wayland --c 4) >/tmp/cube.log 2>/tmp/wsi.trace; then
      echo "Native Wayland Vulkan presentation failed"
      rm -f /tmp/wsi.trace
      return 1
    fi
    if grep -Eq 'zwp_linux_buffer_params_v1.*[.]create(_immed)?[(]' /tmp/wsi.trace; then
      vk_buffer=dmabuf
    elif grep -Eq 'wl_shm_pool.*[.]create_buffer[(]' /tmp/wsi.trace; then
      vk_buffer=shm
    fi
    # Some Vulkan Tools versions write the device name to stderr.
    grep '^Selected GPU ' /tmp/wsi.trace >>/tmp/cube.log || true
    rm -f /tmp/wsi.trace
  elif ! (cube_exec xcb --c 4) > /tmp/cube.log 2>&1; then
    head -c 1024 /tmp/cube.log
    return 1
  fi
  vk_device=$(sed -n 's/^Selected GPU [0-9]*: //p' /tmp/cube.log | head -n1 | cut -c1-150)
  [ -n "$vk_device" ] || return 1
  vk_wsi=$2
}
hardware_vk() {
  echo "$vk_device" | grep -Eqi 'type: .*(integrated|discrete)' &&
    ! echo "$vk_device" | grep -Eqi 'llvmpipe|lavapipe|softpipe|swiftshader|software'
}
probe_platform() {
  if [ "$wayland" = on ] && probe_vk "$1" wayland; then return 0; fi
  probe_vk "$1" xcb
}
if [ "$wayland" = on ]; then
  # Keep the socket path short enough in Android's private PRoot bind.
  export XDG_RUNTIME_DIR=/tmp/w
  if [ -z "${WAYLAND_DISPLAY:-}" ]; then
    mkdir -m700 "$XDG_RUNTIME_DIR" /tmp/labwc
    if [ "$environment" = cutefish ] && [ "${native_cutefish:-off}" = on ]; then
      # labwc has only one client here, the entire Cutefish desktop.
      # An empty keyboard section loads labwc's default window shortcuts.
      # A single explicit None binding with no <default/> suppresses that
      # list, so Alt+F4, Alt+Tab and friends reach the nested desktop.
      cat > /tmp/labwc/rc.xml <<'RULES'
<labwc_config>
  <keyboard>
    <keybind key="A-F4"><action name="None" /></keybind>
  </keyboard>
</labwc_config>
RULES
    elif [ "$environment" = cutefish ]; then
      cat > /tmp/labwc/rc.xml <<'RULES'
<labwc_config>
  <windowRules>
    <windowRule identifier="cutefish-filemanager" title="Desktop" skipTaskbar="yes" skipWindowSwitcher="yes">
      <action name="SetDecorations" decorations="none" />
      <action name="Maximize" />
      <action name="ToggleAlwaysOnBottom" />
    </windowRule>
  </windowRules>
</labwc_config>
RULES
    fi
    export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=LXQt:labwc
    export WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=1 WLR_RENDERER=pixman
    export WLR_LIBINPUT_NO_DEVICES=1
    if [ "$profile" = alpine ] && [ "${vk_compositor:-off}" = on ] && [ "$gpu" = auto ]; then
      export LUMINUX_COMPOSITION=no-drm
      if [ -n "$node" ] && [ "$vk_choice" = xclipse ] &&
          [ -s /tmp/guest-vk.json ] && [ -s /tmp/guest-vk.so ]; then
        echo "Trying labwc Vulkan composition on the selected DRM render node"
        rc=0
        (
          export WLR_RENDERER=vulkan WLR_RENDER_DRM_DEVICE="$node" LUMINUX_COMPOSITION=vulkan
          export VK_DRIVER_FILES=/tmp/guest-vk.json VK_ICD_FILENAMES=/tmp/guest-vk.json
          if [ -s /tmp/compositor/libdrm.so.2 ]; then
            export LD_LIBRARY_PATH=/tmp/compositor
          fi
          unset MESA_VK_WSI_DEBUG
          exec dbus-run-session -- labwc -C /tmp/labwc -S "/bin/sh /tmp/desktop.sh"
        ) || rc=$?
        # Never restart a desktop after it was made available to the user.
        if [ -f /tmp/wl-accepted ]; then exit "$rc"; fi
        # Only app-defined stage names enter the graphics report.
        export LUMINUX_COMPOSITION=fallback-labwc
        for stage in output present gpu dmabuf capture; do
          if [ -f "/tmp/wl-check-$stage" ]; then export LUMINUX_COMPOSITION=fallback-$stage; fi
        done
        echo "Vulkan compositor preflight failed. Starting Pixman."
      fi
    fi
    echo "Starting labwc with a private headless Wayland output"
    if [ "$cf_gpu_required" = yes ]; then
      rc=0
      dbus-run-session -- labwc -C /tmp/labwc -S "/bin/sh /tmp/desktop.sh" || rc=$?
      for code in 91 92 93; do
        if [ -d "/tmp/cutefish-gpu-$code" ]; then exit "$code"; fi
      done
      exit "$rc"
    fi
    exec dbus-run-session -- labwc -C /tmp/labwc -S "/bin/sh /tmp/desktop.sh"
  fi
else
  export DISPLAY=:81 XAUTHORITY=/tmp/auth
fi
mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
umask 077
mkdir -p /tmp/.X11-unix
# Cutefish validates the sticky bit before binding its private, lazy
# XWayland sockets. Only change our own newly staged session directory.
if [ "${native_cutefish:-off}" = on ] && [ ! -L /tmp/.X11-unix ] && [ -O /tmp/.X11-unix ]; then
  chmod +t /tmp/.X11-unix
fi
# Each launch owns a new private /tmp. Publish a single FamilyLocal record
# before starting any clients. xauth's shared-file lock needs hard links
# that Android can deny even in a writable app directory.
write_authority() (
  export LC_ALL=C
  host=$(uname -n)
  length=$(printf '%s' "$host" | wc -c)
  [ "$length" -gt 0 ] && [ "$length" -lt 256 ] || exit 1
  tmp=$(mktemp /tmp/.auth.XXXXXX)
  trap 'rm -f "$tmp"' EXIT
  # Xauthority uses big-endian 16-bit lengths. Write random bytes directly
  # to the file, never through a shell variable, command line or log.
  printf '\001\000\000%b%s\000\002%s\000\022%s\000\020' \
    "\\0$(printf '%03o' "$length")" "$host" "81" MIT-MAGIC-COOKIE-1 > "$tmp" || exit 1
  head -c 16 /dev/urandom >> "$tmp" || exit 1
  [ "$(wc -c < "$tmp")" -eq "$((46+length))" ] || exit 1
  mv "$tmp" "$XAUTHORITY"
)
if [ "$wayland" != on ] && ! write_authority; then
  echo "Could not create private X11 credentials. Stop this session and retry." >&2
  exit 1
fi
# Use private local sockets only. Android supplies either a fixed render node
# name or a software request, never guest-provided command line options.
xserver=Xvnc
vncctl=vncconfig
if [ "$profile" != alpine ]; then
  xserver=Xtigervnc
  vncctl=tigervncconfig
elif [ "$wayland" != on ] && [ -x /tmp/Xvnc ] && /tmp/Xvnc -help 2>&1 | grep -qi -- '-rendernode'; then
  xserver=/tmp/Xvnc
  echo "DRI3-capable Xvnc loaded"
fi
if [ "$wayland" != on ] && [ -n "$node" ]; then
  if ! command -v glxinfo >/dev/null; then
    node=; reason=no-tools
  elif ! "$xserver" -help 2>&1 | grep -qi -- '-rendernode'; then
    node=; reason=no-dri3
  fi
fi

start_server() {
  # Xorg's displayfd mode reports readiness without a hard-linked PID lock.
  # Keep the explicit display number to match the local authorization record.
  : > /tmp/display-ready || return 1
  "$xserver" "$DISPLAY" -displayfd 3 -auth "$XAUTHORITY" -geometry "$geometry" -depth 24 -extension MIT-SHM -nolisten tcp \
    -s 0 -FrameRate "$refresh" -AllowOverride FrameRate \
    -rfbport -1 -rfbunixpath /tmp/screen -rfbunixmode 0600 -SecurityTypes None \
    -AcceptCutText=0 -SendCutText=0 "$@" 3>/tmp/display-ready &
  server=$!
  for tick in $(seq 1 60); do
    if [ -S /tmp/screen ] && grep -qx 81 /tmp/display-ready; then return 0; fi
    kill -0 "$server" 2>/dev/null || return 1
    sleep .25
  done
  return 1
}
stop_server() {
  # Remove only our temporary GTK link, even if the user changed themes.
  if [ -n "${caption_css:-}" ] && [ "$(readlink "$caption_css" || :)" = /tmp/w/luminux-controls/current/gtk4.css ]; then
    rm -f -- "$caption_css" || :
  fi
  [ -n "${server:-}" ] || return 0
  kill "$server" 2>/dev/null || true
  wait "$server" 2>/dev/null || true
  server=
}
probe_gl() {
  if command -v glxinfo >/dev/null; then
    # A driver can print a renderer before crashing. Only a completed
    # probe can qualify for acceleration, and SIGTERM may be ignored.
    if ! timeout -k 2 10 glxinfo -B >/tmp/gl.txt 2>&1; then
      head -c 1000 /tmp/gl.txt
      renderer=
      return 0
    fi
    cat /tmp/gl.txt
    renderer=$(sed -n 's/^OpenGL renderer string: //p' /tmp/gl.txt | head -n1 | cut -c1-150)
  else
    renderer=
  fi
}
trap 'stop_server' EXIT
if [ "$wayland" = on ]; then
  xserver=labwc
  if [ "$composition" = vulkan ]; then : > /tmp/wl-check-output; fi
  wl_output=$(timeout -k 1 4 wlr-randr | awk '/^HEADLESS-/ {print $1; exit}')
  [ -n "$wl_output" ] || { echo "No Wayland output"; exit 1; }
  timeout -k 1 4 wlr-randr --output "$wl_output" --custom-mode "${geometry}@${refresh}Hz"
  echo "Wayland output $wl_output $geometry at $refresh Hz"
  if [ "$composition" = vulkan ]; then
    # Require actual native GPU presentation, DMA-BUF creation by the cube
    # and successful capture through our Android-facing image format.
    : > /tmp/wl-check-present
    probe_vk /tmp/guest-vk.json wayland || exit 1
    : > /tmp/wl-check-gpu
    hardware_vk || exit 1
    : > /tmp/wl-check-dmabuf
    [ "$vk_buffer" = dmabuf ] || exit 1
    : > /tmp/wl-check-capture
    [ "$(timeout -k 1 4 /tmp/luminux-wl "$geometry" --probe)" = dmabuf ] || exit 1
    : > /tmp/wl-accepted
    unset LD_LIBRARY_PATH
  fi
  (
    if [ "$composition" = vulkan ]; then export LD_LIBRARY_PATH=/tmp/compositor; fi
    if [ "${native_cutefish:-off}:${cutefish_direct:-off}" = on:on ]; then
      exec /tmp/luminux-wl "$geometry" --cutefish
    fi
    exec /tmp/luminux-wl "$geometry"
  ) &
  server=$!
  for tick in $(seq 1 60); do
    if [ -S /tmp/screen ]; then break; fi
    kill -0 "$server" 2>/dev/null || { echo "Wayland bridge stopped"; exit 1; }
    sleep .2
  done
  [ -S /tmp/screen ] || exit 1
  # GLX and gears still use Xwayland, independent of the cube's WSI.
  reason=driver
  if [ "$cf_gpu_required" = yes ]; then
    # The native desktop never uses the outer GLX software baseline.
    renderer=
  else
    export LIBGL_ALWAYS_SOFTWARE=1
    probe_gl
  fi
elif [ -n "$node" ]; then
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
    rm -f /tmp/screen
    node=
  fi
fi
if [ "$wayland" != on ] && [ -z "$node" ]; then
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
# Keep the exact GPU and WSI proven by the compositor preflight.
vk_status=missing
vk_device=${vk_device:-}
if [ "$wayland" = on ] && [ "$composition" = vulkan ]; then
  vk_status=$vk_choice
elif command -v vkcube >/dev/null; then
  vk_device=
  unset VK_DRIVER_FILES VK_ICD_FILENAMES VK_ADD_DRIVER_FILES
  vk_status=disabled
  if [ "$gpu" = auto ]; then
    vk_status=no-node
    case "$vk_choice" in
      adreno|xclipse)
        vk_status=driver
        if [ -s /tmp/guest-vk.json ] && [ -s /tmp/guest-vk.so ]; then
          # Android stages the matching glibc or musl ICD in this session.
          # Xtigervnc without DRI3 still supports hardware rendering through
          # CPU-visible XCB presentation. Verify that combination first.
          export MESA_VK_WSI_DEBUG=sw
          if probe_platform /tmp/guest-vk.json && hardware_vk; then
            vk_status=$vk_choice
          elif [ "$cf_gpu_required" = yes ]; then
            # A new process and a cold shader cache, on the same pinned ICD.
            echo "Retrying hardware Vulkan without cached shaders."
            export MESA_SHADER_CACHE_DISABLE=true
            if probe_platform /tmp/guest-vk.json && hardware_vk; then vk_status=$vk_choice; fi
          fi
        fi
        ;;
      none) ;;
      *) exit 64 ;;
    esac
  fi
  if [ "$vk_status" != adreno ] && [ "$vk_status" != xclipse ]; then
    if [ "$cf_gpu_required" = yes ]; then gpu_start_failed 91; fi
    unset MESA_VK_WSI_DEBUG
    vk_device=
    # LLVM's shader compiler can exceed the musl default thread stack. This
    # data-only ELF requests 2 MiB stacks at startup for software sessions.
    if [ "$profile" = alpine ] && [ -f /tmp/luminux-stack.so ]; then export LD_PRELOAD=/tmp/luminux-stack.so; fi
    # Restrict discovery to Lavapipe even if other ICDs were installed by the user.
    set -- /usr/share/vulkan/icd.d/lvp*.json
    if [ -f "$1" ] && probe_platform "$1" && echo "$vk_device" | grep -Eqi 'llvmpipe|lavapipe|type: .*cpu'; then
      vk_status=software-$vk_status
    else
      vk_status=unavailable
      vk_device=
      unset VK_DRIVER_FILES VK_ICD_FILENAMES LD_PRELOAD
    fi
  fi
elif [ "$cf_gpu_required" = yes ]; then
  gpu_start_failed 91
fi
# Keep the original GLX renderer until the replacement passes. Zink uses
# the same single Vulkan ICD as the presentation probe above. Xvnc may
# lack DRM format modifiers, so permit Kopper's X11 copy path.
enable_zink() {
  unset LIBGL_ALWAYS_SOFTWARE
  export MESA_LOADER_DRIVER_OVERRIDE=zink GALLIUM_DRIVER=zink LIBGL_KOPPER_DRI2=true
}
probe_zink() (
  enable_zink
  timeout -k 2 10 glxinfo -B >/tmp/zink.txt 2>&1 || exit 1
  grep -qi '^OpenGL renderer string: .*zink' /tmp/zink.txt &&
    grep -q '^direct rendering: Yes' /tmp/zink.txt &&
    grep -qi 'Accelerated: yes' /tmp/zink.txt &&
    ! grep -Eqi '^OpenGL renderer string: .*(llvmpipe|lavapipe|swiftshader|softpipe|swrast|software)' /tmp/zink.txt
)
# End Zink helpers
if [ "$reason" != accelerated ] && { [ "$vk_status" = xclipse ] || [ "$vk_status" = adreno ]; }; then
  if [ "${zink:-on}" = off ]; then
    reason=zink-off
  elif probe_zink; then
    enable_zink
    renderer=$(sed -n 's/^OpenGL renderer string: //p' /tmp/zink.txt | head -n1 | cut -c1-150)
    reason=zink
  else
    reason=zink-failed
    echo "Zink did not confirm accelerated GLX on the outer display."
    head -c 1000 /tmp/zink.txt || true
  fi
fi
# This opt-in must survive both shell and Store process launches.
# Only expose an acceleration candidate after the Linux presentation tests.
unset LUMINUX_BROWSER_GPU LUMINUX_REEF_GPU LUMINUX_REEF_GL LUMINUX_ARTCRAFT_GPU
if [ "$environment" = cutefish ] && [ "${native_cutefish:-off}" != on ] && [ "$gpu" = auto ] &&
   [ "${VK_DRIVER_FILES:-}" = /tmp/guest-vk.json ]; then
  case "$vk_status" in
    adreno|xclipse)
      export LUMINUX_BROWSER_GPU="$vk_status" LUMINUX_REEF_GPU="$vk_status"
      if [ "$vk_wsi" = wayland ] && hardware_vk; then export LUMINUX_ARTCRAFT_GPU="$vk_status"; fi
      if [ "$reason" = zink ]; then export LUMINUX_REEF_GL=zink; fi
      ;;
  esac
fi
echo "Luminux Vulkan: $vk_status $vk_device"
printf '%s\n%s\n%s\n%s\n%s\n%s\n' "$reason" "$renderer" "$xserver" "$vk_status" "$vk_device" "${LUMINUX_PIDS:-proot}" > /tmp/graphics.tmp
if command -v glxgears >/dev/null; then echo gears; else echo none; fi >> /tmp/graphics.tmp
gears_copy=no
if [ "$wayland" = on ]; then
  if [ -z "$vk_device" ]; then vk_wsi=unavailable; vk_buffer=unknown; fi
  printf '%s\n' "$composition" "$vk_wsi" "$vk_buffer" >> /tmp/graphics.tmp
  # Successful glxinfo context creation doesn't prove that Xwayland can
  # present Zink frames. Advertise the same XCB copy option as cube_exec.
  if [ "$composition" = vulkan ] && [ "$vk_status" = xclipse ] && [ "$reason" = zink ]; then
    gears_copy=yes
    echo gears-xcb-copy >> /tmp/graphics.tmp
  fi
  echo "Wayland compositor: $composition, Vulkan platform: $vk_wsi, buffers: $vk_buffer"
fi
mv /tmp/graphics.tmp /tmp/graphics
echo "Luminux renderer: $reason $renderer"

if [ "$audio" = on ] && command -v pulseaudio >/dev/null; then
  export PULSE_RUNTIME_PATH=/tmp/pulse PULSE_SERVER=unix:/tmp/pulse/native
  mkdir -p "$PULSE_RUNTIME_PATH"
  cat > /tmp/luminux.pa <<'PA'
.fail
load-module module-native-protocol-unix socket=/tmp/pulse/native
# Keep the monitor's output continuous across short streams. Android
# cannot replay a portion of PCM that PulseAudio later rewinds.
load-module module-null-sink sink_name=luminux format=s16le rate=48000 channels=2 norewinds=true
load-module module-simple-protocol-unix socket=/tmp/audio.pcm source=luminux.monitor record=true playback=false format=s16le rate=48000 channels=2
set-default-sink luminux
PA
  pulseaudio -n --file=/tmp/luminux.pa --daemonize=no --exit-idle-time=-1 \
    --disable-shm=yes --use-pid-file=no --log-target=stderr &
else
  : > /tmp/audio-disabled
fi

# Keep the failed attempt's exit status separate from the final result.
# Never switch drivers or restart the session to recover a failed demo.
cube_attempt() {
  cube_exec "$@" &
  demo=$!
  sleep .6
  launched=no
  if kill -0 "$demo" 2>/dev/null; then
    launched=yes
    if [ "$state" = busy ]; then
      mv "$base.busy" "$base.running" || return 1
      state=running
    fi
  fi
  rc=0
  wait "$demo" || rc=$?
  if [ "$launched" = yes ]; then
    case "$rc" in
      0|124|143) : > "$base.$1-ok"; return 0 ;;
    esac
  fi
  echo "Luminux: vkcube $1 exited $rc (started: $launched)" >&2
  : > "$base.$1-$rc"
  return 1
}

# Android offers one text selection or one file at a time. Only this Linux
# user handles paths in the guest. Never source or evaluate request data.
exchange_request() (
  umask 077
  base=${1%.request}
  id=${base##*-}
  case "$id" in ""|*[!0-9a-f]*) exit 0 ;; esac
  [ "${#id}" -eq 32 ] || exit 0
  mv "$1" "$base.busy" || exit 0
  trap 'mv "$base.busy" "$base.failed" 2>/dev/null || true' EXIT
  finish() {
    mv "$base.busy" "$base.$1"
    trap - EXIT
    exit 0
  }
  if [ "${native_cutefish:-off}" = on ]; then export WAYLAND_DISPLAY=cutefish-0; fi
  folder="$HOME/Android"
  valid_name() {
    case "$1" in ""|.*|-*|*[!a-zA-Z0-9_.,+@\(\)\ -]*) return 1 ;; esac
    [ "${#1}" -le 160 ]
  }
  case "${base%-*}" in
    /tmp/share-copy)
      [ -s "$base.data" ] && [ -f "$base.data" ] && [ ! -L "$base.data" ] || exit 1
      if [ "$wayland" = on ]; then
        command -v wl-copy >/dev/null || finish missing
        timeout -k 1 5 wl-copy --type 'text/plain;charset=utf-8' < "$base.data"
      else
        command -v xclip >/dev/null || finish missing
        timeout -k 1 5 xclip -selection clipboard -in < "$base.data"
      fi
      ;;
    /tmp/share-paste)
      if [ "$wayland" = on ]; then
        command -v wl-paste >/dev/null || finish missing
        set -- wl-paste --no-newline --type text
      else
        command -v xclip >/dev/null || finish missing
        set -- xclip -selection clipboard -out
      fi
      timeout -k 1 5 "$@" | head -c 262145 > "$base.result"
      [ -s "$base.result" ] || finish empty
      ;;
    /tmp/share-list|/tmp/share-import|/tmp/share-export)
      [ ! -L "$folder" ] || exit 1
      mkdir -p "$folder"
      if [ "${base%-*}" = /tmp/share-list ]; then
        for path in "$folder"/*; do
          if [ -f "$path" ] && [ ! -L "$path" ] && valid_name "${path##*/}"; then
            printf '%s\n' "${path##*/}"
          fi
        done | head -n 256 > "$base.result"
      else
        name=$(head -c 161 "$base.name")
        valid_name "$name" || exit 1
        dest="$folder/$name"
        if [ "${base%-*}" = /tmp/share-import ]; then
          if [ -e "$dest" ] || [ -L "$dest" ]; then finish exists; fi
          [ -f "$base.data" ] && [ ! -L "$base.data" ] || exit 1
          stage=$(mktemp "$folder/.transfer.XXXXXX")
          if ! cp "$base.data" "$stage" || ! mv -n "$stage" "$dest" || [ -e "$stage" ]; then
            rm -f "$stage"
            exit 1
          fi
        else
          [ -f "$dest" ] && [ ! -L "$dest" ] || exit 1
          head -c 268435457 "$dest" > "$base.result"
        fi
      fi
      ;;
    *) exit 1 ;;
  esac
  finish done
)

# Process display requests in order in one worker. Update its mode, rate
# and scale only after the compositor accepts the whole transaction.
output_request() {
  base=${1%.request}
  number=${base##*-}
  case "$number" in ''|*[!0-9]*) return 0 ;; esac
  mv "$1" "$base.busy" || return 0
  option=${base%-*}
  value=${option##*-}
  next_geometry=$geometry
  next_refresh=$refresh
  next_scale=$output_scale
  valid=no
  result=failed
  case "${option%-*}" in
    /tmp/test-mode)
      if [ "$wayland" = on ]; then
        case "$value" in
          720) next_geometry=1280x720; valid=yes ;;
          900) next_geometry=1600x900; valid=yes ;;
          1080) next_geometry=1920x1080; valid=yes ;;
        esac
      fi
      ;;
    /tmp/test-scale)
      case "$value" in
        100) next_scale=1; valid=yes ;;
        120) next_scale=1.2; valid=yes ;;
        125) next_scale=1.25; valid=yes ;;
        150) next_scale=1.5; valid=yes ;;
        200) next_scale=2; valid=yes ;;
      esac
      ;;
    /tmp/test-refresh)
      if valid_rate "$value"; then next_refresh=$value; valid=yes; fi
      ;;
  esac
  if [ "$valid" = yes ]; then
    if [ "$wayland" = on ]; then
      if timeout -k 1 4 wlr-randr --output "$wl_output" \
          --custom-mode "${next_geometry}@${next_refresh}Hz" --scale "$next_scale"; then
        if [ "${native_cutefish:-off}:${cutefish_direct:-off}" = on:on ] &&
           [ "$geometry:$output_scale" != "$next_geometry:$next_scale" ]; then
          # Use the parent viewport for subsequent live size or scale changes.
          if [ "$next_geometry:$next_scale" = "$initial_geometry:1" ]; then
            rmdir /tmp/cutefish.scaled 2>/dev/null || true
          else
            mkdir /tmp/cutefish.scaled 2>/dev/null || true
          fi
        fi
        geometry=$next_geometry
        refresh=$next_refresh
        output_scale=$next_scale
        result=done
        if [ "${native_cutefish:-off}" = on ]; then
          # Publish after the parent accepts the mode. Report a failure
          # without abandoning the request worker or its other clients.
          if rate_file=$(mktemp /tmp/cf-rate.XXXXXXXX) &&
             printf '%s\n' "$refresh" > "$rate_file" &&
             mv -Tf "$rate_file" /tmp/cutefish.rate; then
            :
          else
            [ -z "$rate_file" ] || rm -f "$rate_file"
            result=failed
          fi
        fi
      fi
    elif [ "${option%-*}" = /tmp/test-scale ]; then
      if timeout -k 1 4 xrandr --dpi "$((96 * value / 100))"; then result=done; fi
    elif timeout -k 1 2 "$vncctl" -set "FrameRate=$next_refresh" &&
        [ "$(timeout -k 1 2 "$vncctl" -get FrameRate)" = "$next_refresh" ]; then
      refresh=$next_refresh
      result=done
    fi
  fi
  mv "$base.busy" "$base.$result" || return 0
}

# Requests are empty files published atomically inside this session.
# Never execute a request as shell text.
test_request() (
  base=${1%.request}
  number=${base##*-}
  case "$number" in ''|*[!0-9]*) exit 0 ;; esac
  mv "$1" "$base.busy" || exit 0
  case "${base%-*}" in
    /tmp/test-vulkan-fifo|/tmp/test-vulkan-mailbox|/tmp/test-vulkan-mailbox-copy)
      # Compare native Wayland pacing without leaking a Mesa override to
      # the desktop, compositor, startup probe or normal cube request.
      if [ "$wayland" != on ] || [ "$vk_wsi" != wayland ] || [ -z "$vk_device" ]; then
        mv "$base.busy" "$base.failed"
        exit 0
      fi
      # vkcube checks the surface modes before it creates the swapchain.
      # Scope the selection to this child and let unsupported modes fail.
      unset MESA_VK_WSI_PRESENT_MODE
      case "${base%-*}" in
        /tmp/test-vulkan-fifo) present_mode=2 ;;    # VK_PRESENT_MODE_FIFO_KHR
        /tmp/test-vulkan-mailbox) present_mode=1 ;; # VK_PRESENT_MODE_MAILBOX_KHR
        /tmp/test-vulkan-mailbox-copy)
          # Keep the native client, window size, ICD and compositor fixed.
          # Request the CPU-visible client images used with Pixman.
          present_mode=1
          export MESA_VK_WSI_DEBUG=sw,noshm
          ;;
      esac
      state=busy
      if cube_attempt wayland --present_mode "$present_mode"; then
        mv "$base.$state" "$base.done"
      else
        mv "$base.$state" "$base.failed"
      fi
      ;;
    /tmp/test-vulkan)
      if [ -z "$vk_device" ]; then mv "$base.busy" "$base.failed"; exit 0; fi
      state=busy
      if cube_attempt "$vk_wsi"; then
        mv "$base.$state" "$base.done"
      elif [ "$vk_wsi" = wayland ] && [ -n "${DISPLAY:-}" ] && cube_attempt xcb; then
        mv "$base.$state" "$base.done"
      else
        mv "$base.$state" "$base.failed"
      fi
      ;;
    /tmp/test-opengl|/tmp/test-opengl-copy)
      if [ "${base%-*}" = /tmp/test-opengl-copy ]; then
        if [ "$gears_copy" != yes ]; then
          mv "$base.busy" "$base.failed"
          exit 0
        fi
        # Only this child uses CPU-visible XCB images. Keep the selected
        # Vulkan ICD, Zink, labwc and other Wayland clients unchanged.
        unset WAYLAND_DISPLAY
        export MESA_VK_WSI_DEBUG=sw
        echo "Luminux: running glxgears with Xwayland copy presentation"
      fi
      set -- glxgears -geometry 400x400
      timeout -k 2 10 "$@" &
      demo=$!
      sleep .6
      if ! kill -0 "$demo" 2>/dev/null; then
        echo "Luminux: $1 exited during launch" >&2
        mv "$base.busy" "$base.failed"
        exit 0
      fi
      mv "$base.busy" "$base.running"
      rc=0
      wait "$demo" || rc=$?
      case "$rc" in
        0|124|143) mv "$base.running" "$base.done" ;;
        *) echo "Luminux: $1 exited $rc" >&2; mv "$base.running" "$base.failed" ;;
      esac
      ;;
    /tmp/test-audio)
      mv "$base.busy" "$base.running"
      if [ "$audio" = on ] && timeout -k 1 8 paplay --device=luminux --latency-msec=40 /tmp/test.wav; then
        mv "$base.running" "$base.done"
      else
        echo "Luminux: paplay failed" >&2
        mv "$base.running" "$base.failed"
      fi
      ;;
  esac
)
(
  initial_geometry=$geometry
  output_scale=1
  while true; do
    for exchange in /tmp/share-*.request; do
      if [ -f "$exchange" ]; then exchange_request "$exchange" & fi
    done
    for update in /tmp/test-mode-*-*.request /tmp/test-scale-*-*.request /tmp/test-refresh-*-*.request; do
      if [ -f "$update" ]; then output_request "$update"; fi
    done
    for request in /tmp/test-vulkan-*.request /tmp/test-opengl-*.request /tmp/test-audio-*.request; do
      if [ -f "$request" ]; then test_request "$request" & fi
    done
    sleep .5
  done
) &
mkdir -p /tmp/.ICE-unix
cd "$HOME"
# Session launcher only. No Linux filename or URI crosses this request.
mkdir -p /tmp/luminux-share/applications
if [ "$environment" != cutefish ]; then
cat > /tmp/luminux-share/applications/luminux-lock.desktop <<'LOCK'
[Desktop Entry]
Type=Application
Name=Lock desktop in Luminux
Icon=system-lock-screen
Categories=System;
Exec=/bin/sh -c ": > /tmp/lock-desktop.request"
Terminal=false
LOCK
cat > /tmp/luminux-share/applications/luminux-bulk.desktop <<'BULK'
[Desktop Entry]
Type=Application
Name=Luminux File Transfer
Icon=folder
Categories=Utility;
Exec=/bin/sh -c ": > /tmp/bulk-files.request"
Terminal=false
BULK
fi
cutefish_logout() {
  # Keep the controller alive while it flushes the guest. The KVM worker
  # is independent of this compositor, but its controller is a child here.
  if [ "${LUMINUX_KVM:-}" = 1 ] && [ -f /tmp/luminux-kvm/lock ]; then
    timeout -k 1 22 /usr/bin/python3 -I - <<'DRAIN' || true
import fcntl, os, stat
fd = os.open("/tmp/luminux-kvm/lock", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
if stat.S_ISREG(os.fstat(fd).st_mode):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        try:
            os.close(os.open("/tmp/luminux-kvm.stop", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)
DRAIN
  fi
  kill "$server" 2>/dev/null || true
  exit 0
}
prepare_cutefish() {
  mkdir -p Desktop /tmp/luminux-bin "$XDG_DATA_HOME/icons" "$XDG_DATA_HOME/applications" "$XDG_CONFIG_HOME/cutefish"
  # Debian 13 sets GDK_BACKEND=x11 in audacity.desktop. The nested
  # compositor has no X display. Keep the package's %F expansion and
  # resolve its bare executable through this session's private PATH.
  if [ "${native_cutefish:-off}" = on ]; then
    cat > /tmp/luminux-bin/audacity <<'AUDACITY'
#!/bin/sh
if [ "${WAYLAND_DISPLAY:-}" = cutefish-0 ] && [ -z "${DISPLAY:-}" ] && [ -x /usr/bin/audacity ]; then
  unset LD_LIBRARY_PATH
  export GDK_BACKEND=wayland
  # Android can omit SysV IPC or restrict its syscalls. Keep the
  # reviewed single-instance protocol private to this session even if
  # the host exposes its own /proc/sysvipc entries.
  case "$(/usr/bin/dpkg-query -W -f='${Version}' audacity 2>/dev/null)" in
    3.7.3+dfsg-*)
      if [ -r /tmp/luminux-audacity-ipc.so ] && [ -z "${LD_PRELOAD:-}" ]; then
        export LD_PRELOAD=/tmp/luminux-audacity-ipc.so
      fi ;;
  esac
fi
exec /usr/bin/audacity "$@"
AUDACITY
    chmod 700 /tmp/luminux-bin/audacity
  fi
  # Share the desktop document policy with guest commands without replacing
  # Debian's xdg-utils. AI providers put their stricter opener ahead of this.
  if [ -x /tmp/luminux-defaults ]; then
    ln -sT /tmp/luminux-defaults /tmp/luminux-bin/xdg-open
  fi
  if [ -x /tmp/artcraft_launch.py ]; then
    # Rebuild only session-local aliases, including apps from older APKs.
    /usr/bin/python3 -I /tmp/artcraft_launch.py --sync || echo "Check ArtCraft launchers in the App Store."
  fi
  if [ -x /tmp/coding_tools.py ]; then
    # A new App Store may run over an older installation. Export a narrowly
    # scoped command directory for T3 provider discovery and terminal use.
    export PATH="$XDG_RUNTIME_DIR/coding-bin:$PATH"
    # A web app can run from the Store without being installed. Give the
    # desktop a private relaunch target for the lifetime of this session.
    # XDG menus ignore these entries. User-installed launchers take priority.
    /usr/bin/python3 -I - <<'WEB_LAUNCHERS' || echo "Check AI in the App Store."
import sys
from pathlib import Path
sys.path.insert(0, "/tmp")
import coding_tools as tools
tools.main(["prepare"])
apps = Path("/tmp/luminux-web/applications")
apps.parent.mkdir(mode=0o700)
apps.mkdir(mode=0o700)
for key in tools.CHAT_URLS:
    entry = apps / tools.launcher(key).name
    with entry.open("x", encoding="utf-8") as output:
        output.write(f"[Desktop Entry]\nType=Application\nName={tools.TOOLS[key]}\nNoDisplay=true\n"
                     f"Icon={tools.icon_path(key)}\nStartupWMClass={entry.stem}\nTerminal=false\n"
                     f"Exec=/tmp/coding_tools.py web {key}\n")
WEB_LAUNCHERS
    /usr/bin/python3 /tmp/coding_tools.py schedule >/dev/null 2>&1 &
  fi
  # Older installations still have the nightly client in the bundle.
  # Route shell commands through a private directory containing only
  # session launchers. Never put the entire temporary directory on PATH.
  for client in cutefish-filemanager cutefish-settings cutefish-system-monitor; do
    if [ -x "/tmp/$client" ]; then ln -sT "/tmp/$client" "/tmp/luminux-bin/$client"; fi
  done
  if [ -x /tmp/luminux-store ]; then
    # The Store uses its script path to find the APK's coding tools and
    # select the current session clients. Preserve that path.
    printf '%s\n' '#!/bin/sh' 'exec /tmp/luminux-store "$@"' > /tmp/luminux-bin/luminux-store
    chmod 700 /tmp/luminux-bin/luminux-store
    if [ "${LUMINUX_CATALOG_INSTALL:-}" = 1 ] && [ -r /tmp/reaper_store.py ]; then
      /usr/bin/python3 -I /tmp/reaper_store.py schedule >/tmp/reaper-update.log 2>&1 &
    fi
    # Register the current APK's installer even on older Cutefish bundles.
    # GIO checks the user's MIME defaults before these session-only files.
    if [ -x /tmp/luminux-defaults ] && /usr/bin/python3 -I /tmp/luminux-defaults --register-deb; then
      export XDG_DATA_DIRS="/tmp/luminux-deb:$XDG_DATA_DIRS"
    fi
  fi
  # Debian's oosplash exits on a process-only procfs, although soffice.bin
  # can run there. Keep the private mount and the packaged files intact.
  # The private PATH also covers live installs and desktop file launches.
  if [ -r /proc/self/status ] && [ ! -r /proc/version ]; then
    cat > /tmp/luminux-bin/libreoffice <<'LIBREOFFICE'
#!/bin/sh
program=/usr/lib/libreoffice/program
if [ ! -x "$program/soffice.bin" ]; then
  echo "Install LibreOffice in the App Store first." >&2
  exit 127
fi
unset LD_LIBRARY_PATH
export SAL_ENABLE_FILE_LOCKING=1
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -f "$program/libvclplug_gtk3lo.so" ]; then
  export SAL_USE_VCLPLUGIN=gtk3
fi
# A new user profile asks the launcher for one clean restart (exit 81).
# Preserve the original working directory, documents and any other status.
"$program/soffice.bin" "$@"
result=$?
if [ "$result" -eq 81 ]; then exec "$program/soffice.bin" "$@"; fi
exit "$result"
LIBREOFFICE
    chmod 700 /tmp/luminux-bin/libreoffice
  fi
  # The toolkit's own registry and theme loader ignore XDG_DATA_DIRS.
  # Only fill absent paths. Never replace user entries or preferences.
  link_default() {
    if [ -e "$1" ] && [ ! -e "$2" ] && [ ! -L "$2" ]; then ln -sT "$1" "$2"; fi
  }
  link_default "$cf/share/icons/Cutefish" "$XDG_DATA_HOME/icons/Cutefish"
  # Retire only the exact host chooser link created by older releases.
  entry="$XDG_DATA_HOME/applications/luminux-bulk.desktop"
  if [ -L "$entry" ] && [ "$(readlink "$entry")" = /tmp/luminux-share/applications/luminux-bulk.desktop ]; then
    rm -f -- "$entry"
  fi
  # Cutefish's bundle registry looks for an application/x-apple-app handler
  # in the home directory even when XDG_DATA_DIRS includes the private tree.
  # Expose the handler only in a session with our unprivileged launcher.
  if [ -x /tmp/luminux-reef ]; then
    mkdir -p "$HOME/Applications" || echo "Reef needs a writable Applications folder."
    cat > /tmp/luminux-reef.desktop <<'REEF'
[Desktop Entry]
Type=Application
Name=Reef
Comment=Open Apple silicon or Universal Mac apps
Icon=application-x-executable
TryExec=/tmp/luminux-reef
Exec=/tmp/luminux-reef %f
MimeType=application/x-apple-app;application/x-apple-diskimage;
Categories=Utility;
Terminal=false
REEF
    # Same ID as the packaged handler, so only one entry handles bundles.
    link_default /tmp/luminux-reef.desktop "$XDG_DATA_HOME/applications/cutefish-reef.desktop"
  fi
  if [ -x /tmp/luminux-windows ]; then
    # Keep this link active during a live install. The Store also launches
    # the chooser directly when the runtime becomes available.
    cat > /tmp/luminux-windows.desktop <<'WINDOWS'
[Desktop Entry]
Type=Application
Name=Windows Apps
Comment=Install Windows software and open applications or documents
Icon=application-x-ms-dos-executable
TryExec=/usr/bin/wine
Exec=/tmp/luminux-windows %f
MimeType=application/vnd.microsoft.portable-executable;application/x-ms-dos-executable;application/x-msdownload;application/x-msi;application/x-ms-installer;
Categories=Utility;
Terminal=false
WINDOWS
    link_default /tmp/luminux-windows.desktop "$XDG_DATA_HOME/applications/luminux-windows.desktop"
  fi
  for source in /opt/luminux-cutefish/current/launchers/*.desktop; do
    entry="$XDG_DATA_HOME/applications/${source##*/}"
    client=/tmp/luminux-share/applications/${source##*/}
    if [ "${source##*/}" = cutefish-filemanager.desktop ] ||
       { [ "${source##*/}" = cutefish-settings.desktop ] && [ -x /tmp/cutefish-settings ]; } ||
       { [ "${source##*/}" = cutefish-system-monitor.desktop ] && [ -x /tmp/cutefish-system-monitor ]; } ||
       { [ "${source##*/}" = luminux-store.desktop ] && [ -x /tmp/luminux-store ]; }; then
      # Keep URI field codes and translations. Replace only the exact
      # symlink older sessions created, leaving custom entries untouched.
      sed -E 's@^(Exec|TryExec)=(/opt/luminux-cutefish/current/usr/bin/|/usr/bin/)?(cutefish-filemanager|cutefish-settings|cutefish-system-monitor|luminux-store)([[:space:]]|$)@\1=/tmp/\3\4@' "$source" > "$client"
      if [ -L "$entry" ] && [ "$(readlink "$entry")" = "$source" ]; then
        ln -sfT "$client" "$entry"
      fi
      source=$client
    elif [ "${source##*/}" = luminux-store.desktop ] && [ -L "$entry" ] && [ "$(readlink "$entry")" = "$client" ]; then
      # A legacy session without an APK Store can still use its own catalog.
      ln -sfT "$source" "$entry"
    fi
    link_default "$source" "$entry"
  done
  prefs="$XDG_CONFIG_HOME/cutefish/services.conf"
  background="$cf/share/backgrounds/cutefishos/default.jpg"
  # The appearance service classifies system images by pathname. Use the
  # standard alias where it points to our bundle so the stock photo is not
  # imported into the user's library on first launch.
  stock=/usr/share/backgrounds/cutefishos/default.jpg
  if [ "$stock" -ef "$background" ]; then background=$stock; fi
  if [ -f "$background" ] && [ ! -e "$prefs" ] && [ ! -L "$prefs" ]; then
    (set -C; printf '[Appearance]\nWallpaper=%s\n\n[Power]\nBatteryScreenOff=-1\nACScreenOff=-1\n' "$background" > "$prefs")
  fi
}

# Cutefish's D-Bus activation files refer to /usr/libexec. This guest keeps
# those executables inside the verified, relocated application bundle.
wait_cutefish_service() {
  for tick in $(seq 1 "$2"); do
    if dbus-send --session --print-reply --reply-timeout=400 --dest=org.freedesktop.DBus \
      /org/freedesktop/DBus org.freedesktop.DBus.NameHasOwner "string:$1" | grep -q 'boolean true'; then
      return 0
    fi
    sleep .1
  done
  return 1
}

start_cutefish_helper() {
  if [ "${native_cutefish:-off}" = on ]; then
    exec /tmp/luminux-client-env "$@"
  fi
  # The legacy panel session has no nested rendering check.
  export LIBGL_ALWAYS_SOFTWARE=1
  exec "$@"
}
start_cutefish_services() {
  if [ -x "$cf/libexec/cutefish-filemanager-daemon" ]; then
    if [ "${native_cutefish:-off}" = on ]; then
      /tmp/luminux-client-env "$cf/libexec/cutefish-filemanager-daemon" &
    else
      "$cf/libexec/cutefish-filemanager-daemon" &
    fi
    wait_cutefish_service org.cutefish.FileOperations 30 || echo "Cutefish file operations failed to start."
  else
    echo "Repeat Install Cutefish preview to restore the file operations service."
  fi
  if [ -x "$cf/bin/cutefish-services" ]; then
    start_cutefish_helper cutefish-services &
    preferences=$!
    for attempt in $(seq 1 40); do
      if dbus-send --session --print-reply --reply-timeout=500 --dest=org.freedesktop.DBus \
        /org/freedesktop/DBus org.freedesktop.DBus.NameHasOwner string:org.cutefish.Services | grep -q 'boolean true'; then
        echo "Cutefish preference service ready."
        break
      fi
      kill -0 "$preferences" 2>/dev/null || { echo "Cutefish preferences unavailable."; break; }
      sleep .1
    done
  fi
  if [ "${native_cutefish:-off}" = on ]; then
    # The compositor starts Files with the desktop connection. If the kernel
    # cannot pass that descriptor, keep dialogs and the dock usable.
    if ! wait_cutefish_service org.cutefish.FileManager 30; then
      LUMINUX_FILE_DIALOGS=1 /tmp/luminux-client-env cutefish-filemanager --daemon &
    fi
  else
    LUMINUX_FILE_DIALOGS=1 cutefish-filemanager --daemon --desktop-window &
    manager=$!
  fi
  wait_cutefish_service org.freedesktop.portal.Desktop 40 || echo "Cutefish file dialogs unavailable."
  # The nested desktop runs no system login manager or autostart services.
  # Use the same private bus and session lifetime as the foreground apps.
  for helper in cutefish-clock-alarms cutefish-calendar-reminders; do
    if [ -x "$cf/bin/$helper" ]; then
      start_cutefish_helper "$cf/bin/$helper" &
    fi
  done
}

# A GLX context on the outer X display and a surfaceless EGL context in the
# shell say nothing about presenting on the inner wl_shm-only display. Use
# the same ICD, WSI and EGL options as real clients. Mesa's sw,noshm
# selects SHM presentation on Xclipse, not the rendering device.
probe_client_frames() {
  frame_rc=0
  result=$(timeout -k 1 5 /tmp/luminux-client-gl) || frame_rc=$?
  if [ "$result" = unverified ]; then client_nonhardware=yes; fi
  [ "$frame_rc" = 0 ] && [ "$result" = zink ]
}
probe_client_vulkan() {
  probe_vk /tmp/guest-vk.json wayland >&2 && hardware_vk && [ "$vk_buffer" = shm ]
}
sync_zink() {
  # Retry in a new process, avoiding stale shaders and submission reordering.
  export ZINK_DEBUG=flushsync,noreorder MESA_SHADER_CACHE_DISABLE=true
}
probe_cutefish_clients() (
  unset LUMINUX_REQUIRE_ZINK EGL_PLATFORM VK_ADD_DRIVER_FILES ZINK_DEBUG MESA_SHADER_CACHE_DISABLE
  if [ "$gpu" != auto ]; then echo "software disabled"; return; fi
  case "$vk_choice" in
    adreno|xclipse) ;;
    *) echo "software missing"; return ;;
  esac
  if [ ! -s /tmp/guest-vk.json ] || [ ! -s /tmp/guest-vk.so ] || ! command -v vkcube >/dev/null; then
    echo "software missing"
    return
  fi
  unset LIBGL_ALWAYS_SOFTWARE D3D_ALWAYS_SOFTWARE LIBGL_KOPPER_DISABLE
  export NODEVICE_SELECT=1 MESA_VK_WSI_DEBUG=sw
  export __EGL_VENDOR_LIBRARY_FILENAMES=/tmp/luminux-egl.json
  if [ "$vk_choice" = xclipse ]; then export MESA_VK_WSI_DEBUG=sw,noshm; fi
  selected=
  client_nonhardware=no
  if probe_client_vulkan; then
    selected=zink-unverified
  else
    export MESA_SHADER_CACHE_DISABLE=true
    if probe_client_vulkan; then
      selected=zink-cold-unverified
      sync_zink
    fi
  fi
  if [ "${zink:-on}" = off ]; then
    case "$selected" in
      "") echo "software vk-failed" ;;
      zink-cold-unverified) echo "$vk_choice zink-off-cold" ;;
      *) echo "$vk_choice zink-off" ;;
    esac
    return
  fi
  enable_zink
  if [ -n "$selected" ]; then
    # The compositor validates both committed buffers. An attach alone can
    # carry all-zero pixels, and reading the client before swap forces a sync.
    if [ -z "${ZINK_DEBUG:-}" ] && probe_client_frames; then
      echo "$vk_choice zink"
      return
    fi
    echo "Verifying submitted frames with synchronized Zink on $vk_choice." >&2
    sync_zink
    if probe_client_frames; then echo "$vk_choice zink-sync"; return; fi

  fi
  # Xclipse RADV 1fb017bd has its own wl_shm fallback on displays without
  # DMA-BUF. Let it choose coherent staging without forcing HOST_CACHED.
  # The linear option also avoids the image-to-buffer blit. Require the
  # same hardware Vulkan and two received EGL frames on each new route.
  if [ "$vk_choice" = xclipse ]; then
    unset ZINK_DEBUG MESA_SHADER_CACHE_DISABLE
    for route in zink-wsi zink-linear; do
      case "$route" in
        zink-wsi|zink-wsi-unverified) export MESA_VK_WSI_DEBUG=noshm ;;
        zink-linear|zink-linear-unverified) export MESA_VK_WSI_DEBUG=noshm,linear ;;
      esac
      echo "Checking Xclipse Wayland presentation ($route)." >&2
      if probe_client_vulkan; then
        if [ -z "$selected" ]; then selected="$route-unverified"; fi
        if probe_client_frames; then echo "xclipse $route"; return; fi
      fi
    done
  fi
  # A failed window test by itself must never bring down the independently
  # verified GPU compositor. Preserve the first passing Vulkan profile,
  # including cache settings, even if every EGL attempt was inconclusive.
  if [ -z "$selected" ]; then echo "software vk-failed"; return; fi
  if [ "$client_nonhardware" = yes ]; then echo "$vk_choice gl-failed"; return; fi
  echo "App frames unverified. Keeping hardware Vulkan with $selected." >&2
  echo "$vk_choice $selected"
)

if [ "${native_cutefish:-off}" = on ]; then
  [ "$profile:$environment:$wayland" = debian:cutefish:on ] || exit 64
  cf=/opt/luminux-cutefish/current/usr
  [ -x /tmp/cutefish-compositor ] && [ -f "$cf/share/cutefish-compositor/shell/application-missing.svg" ] ||
    { echo "Run Install Cutefish preview again to add native shell support." >&2; exit 1; }
  export XDG_DATA_DIRS="$cf/share:/usr/local/share:/usr/share"
  prepare_cutefish
  export PATH="/tmp/luminux-bin:$cf/bin:$PATH"
  # The shell watches this private directory for Store artwork. Start with
  # ordinary theme icons while the first snapshot is rendered offscreen.
  if [ -x /tmp/luminux-store ] && mkdir -m 700 /tmp/luminux-icons; then
    export LUMINUX_STORE_ICONS=1
  fi
  export LD_LIBRARY_PATH="$cf/lib/aarch64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Cutefish QT_QPA_PLATFORM=wayland
  export MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland SHELL=/bin/sh
  # Only the outer labwc talks to the Android bridge. The inner compositor
  # has one private parent, no hardware seat and no mode-setting privileges.
  parent=$WAYLAND_DISPLAY
  unset DISPLAY XAUTHORITY
  export WAYLAND_DISPLAY=cutefish-0
  # Ask Firefox (including separate web app profiles) to use system
  # decorations. GTK negotiates the native frame on this Wayland socket.
  export MOZ_GTK_TITLEBAR_DECORATION="${MOZ_GTK_TITLEBAR_DECORATION:-none}"
  # A GTK header bar can contain tabs, search fields and document actions.
  # Keep those client draws. Only the three caption faces use Cutefish art.
  if mkdir -m 700 /tmp/w/luminux-controls; then
    export LUMINUX_CAPTION_DIR=/tmp/w/luminux-controls
    for version in 3.0 4.0; do
      mkdir -m 700 "$LUMINUX_CAPTION_DIR/gtk-$version"
      printf '[Settings]\ngtk-decoration-layout=close,minimize,maximize:\n' > "$LUMINUX_CAPTION_DIR/gtk-$version/settings.ini"
    done
    export XDG_CONFIG_DIRS="$LUMINUX_CAPTION_DIR:${XDG_CONFIG_DIRS:-/etc/xdg}"
    # GDK/Wayland may read the WM schema before settings.ini. Override
    # just that schema's default. Stored choices still take priority.
    schemas=/usr/share/glib-2.0/schemas
    defaults="$LUMINUX_CAPTION_DIR/schemas"
    if [ -z "${GSETTINGS_SCHEMA_DIR:-}" ] && [ -r "$schemas/org.gnome.desktop.wm.preferences.gschema.xml" ] &&
        mkdir -m 700 "$defaults" &&
        cp "$schemas/org.gnome.desktop.enums.xml" "$schemas/org.gnome.desktop.wm.preferences.gschema.xml" "$defaults/" &&
        printf "%s\n" '[org.gnome.desktop.wm.preferences]' "button-layout='close,minimize,maximize:'" > "$defaults/99_luminux.gschema.override" &&
        glib-compile-schemas --strict "$defaults"; then
      export GSETTINGS_SCHEMA_DIR="$defaults"
    fi
  fi
  # GLVND selects this pair only for GPU clients of the inner Wayland
  # display. Never publish a global vendor or replace the distro's libraries.
  printf '%s\n' '{"file_format_version":"1.0.0","ICD":{"library_path":"/tmp/libEGL_luminux.so.0"}}' >/tmp/luminux-egl.json
  # Shell, Files, services and launchers share an atomic client decision.
  # Never source a session report or reinterpret application arguments.
  rm -f /tmp/clients.status /tmp/clients.status.tmp
  cat > /tmp/luminux-client-env <<'CLIENT_ENV'
#!/bin/sh
unset LUMINUX_REQUIRE_ZINK EGL_PLATFORM GALLIUM_DRIVER MESA_LOADER_DRIVER_OVERRIDE LIBGL_KOPPER_DRI2
unset VK_ADD_DRIVER_FILES MESA_VK_WSI_DEBUG NODEVICE_SELECT ZINK_DEBUG MESA_SHADER_CACHE_DISABLE
unset LUMINUX_BROWSER_GPU LUMINUX_REEF_GPU LUMINUX_REEF_GL LUMINUX_ARTCRAFT_GPU
unset LIBGL_ALWAYS_SOFTWARE D3D_ALWAYS_SOFTWARE LIBGL_KOPPER_DISABLE LUMINUX_CLIENT_GL __EGL_VENDOR_LIBRARY_FILENAMES
read -r driver gl < /tmp/clients.status || exit 93
case "$driver $gl" in
  xclipse\ zink|xclipse\ zink-sync|xclipse\ zink-off|xclipse\ zink-wsi|xclipse\ zink-linear|xclipse\ zink-unverified|\
  xclipse\ zink-cold-unverified|xclipse\ zink-wsi-unverified|xclipse\ zink-linear-unverified|xclipse\ zink-off-cold|\
  adreno\ zink|adreno\ zink-sync|adreno\ zink-off|adreno\ zink-off-cold|adreno\ zink-unverified|adreno\ zink-cold-unverified)
    export VK_DRIVER_FILES=/tmp/guest-vk.json VK_ICD_FILENAMES=/tmp/guest-vk.json NODEVICE_SELECT=1
    export MESA_VK_WSI_DEBUG=sw
    if [ "$driver" = xclipse ]; then
      case "$gl" in
        zink-wsi|zink-wsi-unverified) export MESA_VK_WSI_DEBUG=noshm ;;
        zink-linear|zink-linear-unverified) export MESA_VK_WSI_DEBUG=noshm,linear ;;
        *) export MESA_VK_WSI_DEBUG=sw,noshm ;;
      esac
    fi
    export LUMINUX_ARTCRAFT_GPU="$driver" LUMINUX_BROWSER_GPU="$driver" LUMINUX_REEF_GPU="$driver"
    case "$gl" in zink-cold-unverified|zink-off-cold) export MESA_SHADER_CACHE_DISABLE=true ;; esac
    if [ "$gl" = zink-off ] || [ "$gl" = zink-off-cold ]; then
      export LIBGL_ALWAYS_SOFTWARE=1 LUMINUX_CLIENT_GL=software
    else
      if [ "$gl" = zink-sync ]; then
        export ZINK_DEBUG=flushsync,noreorder MESA_SHADER_CACHE_DISABLE=true
      fi
      export GALLIUM_DRIVER=zink MESA_LOADER_DRIVER_OVERRIDE=zink LIBGL_KOPPER_DRI2=true
      export __EGL_VENDOR_LIBRARY_FILENAMES=/tmp/luminux-egl.json
      case "$gl" in
        *-unverified) export LUMINUX_CLIENT_GL=unverified ;;
        *) export LUMINUX_CLIENT_GL=zink LUMINUX_REEF_GL=zink ;;
      esac
    fi ;;
  software\ disabled|software\ missing|software\ vk-failed)
    export LIBGL_ALWAYS_SOFTWARE=1 LUMINUX_CLIENT_GL=software
    export VK_DRIVER_FILES=/dev/null VK_ICD_FILENAMES=/dev/null
    for manifest in /usr/share/vulkan/icd.d/lvp*.json; do
      if [ -f "$manifest" ]; then export VK_DRIVER_FILES="$manifest" VK_ICD_FILENAMES="$manifest"; break; fi
    done ;;
  *) exit 93 ;;
esac
exec "$@"
CLIENT_ENV
  chmod 700 /tmp/luminux-client-env
  # Apply saved opt-outs before the first client starts. Inventory runs
  # outside the compositor, coalesced by its existing package watcher.
  if [ -r /tmp/menu_integration.py ]; then
    /usr/bin/python3 -I /tmp/menu_integration.py prepare || echo "Menu policy unavailable. Keeping local controls."
    if [ -z "${LUMINUX_STORE_ICONS:-}" ]; then
      /usr/bin/python3 -I /tmp/menu_integration.py sync &
    fi
  fi
  # GTK 3 reads its versioned startup list before creating any display.
  # Do not depend on an asynchronous org.gtk.Settings notification arriving
  # before a GtkMenuBar is mapped. GTK 2 and 4 have different module ABIs.
  if [ -r /tmp/luminux-menu-gtk3.so ]; then
    export GTK3_MODULES="/tmp/luminux-menu-gtk3.so${GTK3_MODULES:+:$GTK3_MODULES}"
  fi
  # The two ABI-specific clients use Qt's plugin metadata check. The
  # plugin directory is private to this session and contains no themes.
  if [ -r /tmp/luminux-menu-qt5.so ] && [ -r /tmp/luminux-menu-qt6.so ] &&
      mkdir -m 700 /tmp/luminux-qt && mkdir -m 700 /tmp/luminux-qt/generic &&
      ln -s /tmp/luminux-menu-qt5.so /tmp/luminux-qt/generic/libluminux-menu-qt5.so &&
      ln -s /tmp/luminux-menu-qt6.so /tmp/luminux-qt/generic/libluminux-menu-qt6.so; then
    export QT_PLUGIN_PATH="/tmp/luminux-qt${QT_PLUGIN_PATH:+:$QT_PLUGIN_PATH}"
    export QT_QPA_GENERIC_PLUGINS="luminux${QT_QPA_GENERIC_PLUGINS:+,$QT_QPA_GENERIC_PLUGINS}"
  fi
  cf_mode=software
  cf_reason=disabled
  if [ "$gpu" = auto ]; then
    cf_reason=unverified
    if [ "${zink:-on}" = off ]; then
      cf_reason=zink-off
    elif { [ "$vk_status" = xclipse ] || [ "$vk_status" = adreno ]; } &&
         [ "${VK_DRIVER_FILES:-}" = /tmp/guest-vk.json ] && hardware_vk; then
      cf_mode=zink
      cf_reason=verified
    fi
  fi
  if [ "$cf_gpu_required" = yes ] && [ "$cf_mode" != zink ]; then gpu_start_failed 91; fi
  start_nested() {
    (
      if [ "${cutefish_direct:-off}" = on ]; then export LUMINUX_CUTEFISH_DIRECT=1; fi
      export LUMINUX_REFRESH="$refresh" LUMINUX_GEOMETRY="$geometry" LUMINUX_PARENT_DISPLAY="$parent"
      if [ "$cf_mode" = zink ]; then
        enable_zink
        unset ZINK_DEBUG
        if [ "$cf_reason" = synchronized ]; then sync_zink; fi
        export LUMINUX_REEF_GL=zink
        # Require GL_RENDERER in the actual EGL context to identify hardware
        # Zink before accepting a frame. The outer GLX probe is independent.
        # The ICD is already pinned. Mesa's implicit device selector can
        # round-trip to cutefish-0 before its event loop is dispatching.
        export NODEVICE_SELECT=1 LUMINUX_REQUIRE_ZINK=1
      else
        unset LUMINUX_REEF_GL
        unset GALLIUM_DRIVER MESA_LOADER_DRIVER_OVERRIDE LIBGL_KOPPER_DRI2 LUMINUX_REQUIRE_ZINK
        export LIBGL_ALWAYS_SOFTWARE=1
      fi
      # No desktop-wide DISPLAY. The native compositor launches its private
      # authenticated XWayland only when an X11-only client connects.
      exec /tmp/cutefish-compositor --no-drm --socket "$WAYLAND_DISPLAY" \
        --xwayland-shm --xwayland-ready-file "$XDG_RUNTIME_DIR/reaper-x11.json"
    ) &
    nested=$!
    for tick in $(seq 1 120); do
      kill -0 "$nested" 2>/dev/null || return 1
      if [ -s /tmp/cutefish.frame ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
        timeout -k 1 6 wayland-info >/dev/null || return 1
        kill -0 "$nested" 2>/dev/null && return 0
      fi
      sleep .25
    done
    echo "Timed out waiting for Cutefish's first rendered frame." >&2
    return 1
  }
  stop_attempt() {
    if kill -0 "$nested" 2>/dev/null; then
      kill "$nested" 2>/dev/null || true
      for tick in $(seq 1 20); do
        kill -0 "$nested" 2>/dev/null || break
        sleep .1
      done
      kill -KILL "$nested" 2>/dev/null || true
    fi
    wait "$nested" 2>/dev/null || true
    # Only pre-client retries in this session's private runtime directory.
    rm -f "$XDG_RUNTIME_DIR/cutefish-0" "$XDG_RUNTIME_DIR/cutefish-0.lock" "$XDG_RUNTIME_DIR/reaper-x11.json" \
          /tmp/cutefish.frames /tmp/cutefish.frame /tmp/cutefish.frame.new /tmp/cutefish.stats /tmp/cutefish.stats.new
  }
  start_gpu_shell() {
    if start_nested; then return 0; fi
    stop_attempt
    echo "Cutefish did not verify the first frame. Retrying on the GPU with synchronized Zink."
    cf_reason=synchronized
    if start_nested; then return 0; fi
    stop_attempt
    return 1
  }
  if [ "$cf_mode" = zink ]; then
    start_gpu_shell || gpu_start_failed 92
  elif ! start_nested; then
    stop_attempt
    echo "Native Cutefish could not start. Turn off Native Cutefish shell and dock and retry." >&2
    exit 1
  fi
  # Publishing this file permits Files and the launcher to start clients.
  # Never publish a failed probe as an instruction to use software GL.
  decision=$(probe_cutefish_clients) || decision=error
  if [ "$cf_gpu_required" = yes ]; then
    case "$decision" in
      "$vk_choice zink"|"$vk_choice zink-sync"|"$vk_choice zink-unverified"|"$vk_choice zink-cold-unverified") ;;
      "xclipse zink-wsi"|"xclipse zink-linear"|"xclipse zink-wsi-unverified"|"xclipse zink-linear-unverified")
        if [ "$vk_choice" != xclipse ]; then stop_attempt; gpu_start_failed 93; fi ;;
      "software vk-failed"|"software missing") stop_attempt; gpu_start_failed 91 ;;
      *) stop_attempt; gpu_start_failed 93 ;;
    esac
  fi
  printf '%s\n' "$decision" > /tmp/clients.status.tmp
  mv -Tf /tmp/clients.status.tmp /tmp/clients.status
  echo "Cutefish client probes: $(cat /tmp/clients.status)"
  # Independent Vulkan pixels with the exact client launcher's selected
  # WSI and cache mode. Never terminate a live GPU shell on a probe error.
  if [ "$cf_gpu_required" = yes ]; then
    vk_result=$(timeout -k 1 8 /tmp/luminux-client-env /tmp/luminux-client-vk) || vk_result=failed
    case "$vk_result" in hardware) ;; *) vk_result=unverified ;; esac
    echo "Cutefish Vulkan app frames: $vk_result"
    echo "$vk_result" > /tmp/clients.vk
  fi
  {
    printf '%s\n%s\n' "$cf_mode" "$cf_reason"
    head -n 1 /tmp/cutefish.frame
    printf '%s\n' "$refresh"
  } > /tmp/cutefish.status.tmp
  mv -Tf /tmp/cutefish.status.tmp /tmp/cutefish.status
  echo "Native Cutefish on $WAYLAND_DISPLAY · $cf_mode · $geometry · $refresh Hz target"
  # GTK 4 has no GTK_MODULES. Publish its per-session sheet only if a
  # user stylesheet does not already exist. Never edit an existing theme.
  if [ -s /tmp/w/luminux-controls/current/gtk4.css ] && mkdir -p "$XDG_CONFIG_HOME/gtk-4.0" &&
      [ ! -L "$XDG_CONFIG_HOME/gtk-4.0" ]; then
    caption_css="$XDG_CONFIG_HOME/gtk-4.0/gtk.css"
    if [ ! -e "$caption_css" ] && [ ! -L "$caption_css" ]; then
      ln -sT /tmp/w/luminux-controls/current/gtk4.css "$caption_css" || :
    fi
  fi
  start_cutefish_services
  /tmp/luminux-client-env cutefish-terminal &
  : > /tmp/native-cutefish.ready
  while kill -0 "$server" 2>/dev/null && kill -0 "$nested" 2>/dev/null; do sleep .5; done
  if kill -0 "$server" 2>/dev/null; then
    # A confirmed Log Out exits the inner compositor normally. End
    # this private bridge only, leaving the Android device running.
    if wait "$nested"; then
      echo "Cutefish logged out."
      cutefish_logout
    elif [ "$?" = 92 ]; then
      gpu_start_failed 92
    fi
    echo "Native Cutefish stopped. Turn off Native Cutefish shell and dock to use the panel." >&2
    exit 1
  fi
  kill "$nested" 2>/dev/null || true
  exit 0
fi
if [ "$environment" = xfce ] || [ "$environment" = plasma ]; then
  # Launch only user components. The distro's full login session expects
  # a system bus, logind and host power controls unavailable in this guest.
  export XDG_SESSION_TYPE=x11 XDG_CONFIG_DIRS=/etc/xdg XDG_DATA_DIRS=/tmp/luminux-share:/usr/local/share:/usr/share
  export SHELL=/bin/sh GDK_BACKEND=x11 QT_X11_NO_MITSHM=1
  mkdir -p Desktop /tmp/luminux-share/applications
  cat > /tmp/luminux-share/applications/luminux-end.desktop <<'ENTRY'
[Desktop Entry]
Type=Application
Name=End Luminux session
Icon=system-log-out
Categories=System;
Exec=/bin/sh -c ": > /tmp/end-session.request"
ENTRY
fi
if [ "$environment" = plasma ]; then
  export XDG_CURRENT_DESKTOP=KDE KDE_FULL_SESSION=true QT_QPA_PLATFORM=xcb
  if [ "$profile" = debian ]; then
    export KDE_SESSION_VERSION=6
  else
    export KDE_SESSION_VERSION=5
  fi
  for menu in plasma- kf5- kde-; do
    if [ -f "/etc/xdg/menus/${menu}applications.menu" ]; then
      export XDG_MENU_PREFIX=$menu
      break
    fi
  done
  # Use a session bus, not systemd or a display manager. Scope conservative
  # Qt Quick settings to the shell so applications in Konsole retain GL.
  dbus-run-session -- /bin/sh -ec '
    openbox &
    cache=kbuildsycoca$KDE_SESSION_VERSION
    if command -v "$cache" >/dev/null; then timeout -k 1 15 "$cache" --noincremental || true; fi
    konsole --separate &
    case "$1" in accelerated|zink) exec plasmashell ;; esac
    exec env QT_QUICK_BACKEND=software plasmashell
  ' plasma "$reason"
  exit $?
fi
if [ "$environment" = xfce ]; then
  export XDG_CURRENT_DESKTOP=XFCE XDG_MENU_PREFIX=xfce-
  # The guest doesn't start a display manager or PAM session. Hand
  # desktop lock actions to Android without touching installed files.
  mkdir -p /tmp/luminux-bin
  printf '%s\n' '#!/bin/sh' ': > /tmp/lock-desktop.request' > /tmp/luminux-bin/xflock4
  chmod 700 /tmp/luminux-bin/xflock4
  export PATH="/tmp/luminux-bin:$PATH"
  dbus-run-session -- /bin/sh -ec '
    openbox &
    xfsettingsd --no-daemon &
    xfdesktop &
    sleep 1
    xfce4-terminal --disable-server &
    exec xfce4-panel
  '
  exit $?
fi
export XDG_CURRENT_DESKTOP=LXQt XDG_SESSION_TYPE=x11 QT_QPA_PLATFORM=xcb
export QT_X11_NO_MITSHM=1 QT_QPA_PLATFORMTHEME=lxqt
if [ "$reason" != zink ] && [ "$reason" != accelerated ]; then export QT_QUICK_BACKEND=software; fi
export SHELL=/bin/sh XDG_MENU_PREFIX=lxqt- XDG_CONFIG_DIRS=/etc/xdg XDG_DATA_DIRS=/usr/local/share:/usr/share
mkdir -p .config/lxqt .config/pcmanfm-qt/lxqt Desktop
# A full login panel can stall on services absent from these rootfs images.
# Keep the menu and task switcher independent of system services. Preserve
# existing panel choices and the distro's Wayland defaults on Alpine.
if [ "$profile" != alpine ] && [ ! -e .config/lxqt/panel.conf ]; then
  cat > .config/lxqt/panel.conf <<'PANEL'
panels=panel1

[panel1]
plugins=mainmenu,desktopswitch,taskbar,worldclock,showdesktop
position=Bottom
desktop=0

[mainmenu]
type=mainmenu
alignment=Left
showText=true
text=Applications

[desktopswitch]
type=desktopswitch

[taskbar]
type=taskbar

[worldclock]
type=worldclock
alignment=Right

[showdesktop]
type=showdesktop
alignment=Right
PANEL
fi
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
# This panel has no host power manager. Keep Leave actions local to this
# desktop. Closing the request file only opens a confirmation in Luminux.
mkdir -p /tmp/luminux-bin /tmp/luminux-share/applications
cat > /tmp/luminux-bin/lxqt-leave <<'LEAVE'
#!/bin/sh
case "${1:-}" in
  ""|--shutdown|--logout) : > /tmp/end-session.request ;;
  --lockscreen|--lock) : > /tmp/lock-desktop.request ;;
  *) exit 1 ;;
esac
LEAVE
if [ "$environment" = cutefish ]; then
  # The LXQt compatibility panel has no login manager. Confirm locally
  # and have this desktop’s own shell stop its server.
  cat > /tmp/luminux-bin/lxqt-leave <<'LEAVE'
#!/usr/bin/python3
import os, sys
from PyQt6.QtWidgets import QApplication, QMessageBox
if sys.argv[1:] not in ([], ["--logout"], ["--shutdown"]):
    sys.exit(1)
application = QApplication(sys.argv[:1])
if QMessageBox.question(None, "Log out of Cutefish?", "All desktop apps will close. Save your work first.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
    os.close(os.open("/tmp/cutefish-logout", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600))
LEAVE
fi
chmod 700 /tmp/luminux-bin/lxqt-leave
export PATH="/tmp/luminux-bin:$PATH"
export XDG_DATA_DIRS="/tmp/luminux-share:$XDG_DATA_DIRS"
# Keep translated labels and icons. Use the shell explicitly for menu
# launchers on filesystems that restrict direct execution of scripts.
for action in shutdown logout leave lockscreen; do
  entry="lxqt-$action.desktop"
  if [ "$environment" = cutefish ] && [ "$action" = lockscreen ]; then
    printf '%s\n' '[Desktop Entry]' 'Hidden=true' > "/tmp/luminux-share/applications/$entry"
    continue
  fi
  if [ -f "/usr/share/applications/$entry" ]; then
    interpreter=/bin/sh
    if [ "$environment" = cutefish ]; then interpreter=/usr/bin/python3; fi
    sed "s|^Exec=.*lxqt-leave|Exec=$interpreter /tmp/luminux-bin/lxqt-leave|" \
      "/usr/share/applications/$entry" > "/tmp/luminux-share/applications/$entry"
  fi
done
if [ "$wayland" = on ]; then
  # LXQt selects its taskbar backend from the compositor name.
  export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=LXQt:labwc QT_QPA_PLATFORM=wayland
  export MOZ_ENABLE_WAYLAND=1 GDK_BACKEND=wayland,x11
  unset QT_X11_NO_MITSHM
  if [ "$environment" = cutefish ]; then
    cf=/opt/luminux-cutefish/current/usr
    export PATH="/tmp/luminux-bin:$cf/bin:$PATH" XDG_DATA_DIRS="$cf/share:$XDG_DATA_DIRS"
    export LD_LIBRARY_PATH="$cf/lib/aarch64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    prepare_cutefish
    if [ -d /tmp/luminux-web/applications ]; then export XDG_DATA_DIRS="$XDG_DATA_DIRS:/tmp/luminux-web"; fi
    # Keep labwc's background in step with the same guest preference as
    # native Cutefish. QSettings reads the service's escaped INI format.
    python3 - "$prefs" "$background" <<'PANEL_BACKGROUND' &
import os, re, subprocess, sys, tempfile
from PyQt6.QtCore import QCoreApplication, QFileSystemWatcher, QSettings, QTimer, QUrl
from PyQt6.QtGui import QColor, QImage

app = QCoreApplication([])
config, default = sys.argv[1:]
watcher = QFileSystemWatcher([os.path.dirname(config)])
active, child = None, None
work = tempfile.TemporaryDirectory(dir=os.environ["XDG_RUNTIME_DIR"])
tile = os.path.join(work.name, "solid.png")

def update():
    global active, child
    prefs = QSettings(config, QSettings.Format.IniFormat)
    prefs.sync()
    color = str(prefs.value("Appearance/BackgroundColor", "#37307c"))
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        color = "#37307c"
    picture = str(prefs.value("Appearance/Wallpaper", default))
    if picture.startswith("file:"):
        picture = QUrl(picture).toLocalFile()
    if not os.path.isabs(picture) or not os.path.isfile(picture):
        picture = default
    args = ["-c", color]
    if str(prefs.value("Appearance/BackgroundType", 0)) == "0" and os.path.isfile(picture):
        args.extend(["-m", "fill", "-i", picture])
    if args == active and child and child.poll() is None:
        return
    previous = child
    # Avoid stretching a single-pixel buffer. On the Pixman backend its
    # edges fade to black instead of staying the chosen solid colour.
    launch = list(args)
    if "-i" not in launch:
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        if image.save(tile):
            launch.extend(["-m", "tile", "-i", tile])
    candidate = subprocess.Popen(["/usr/bin/swaybg", *launch])
    try:
        candidate.wait(timeout=.18)
        if previous and previous.poll() is None:
            return
        candidate = subprocess.Popen(["/usr/bin/swaybg", "-c", color])
    except subprocess.TimeoutExpired:
        pass
    active, child = args, candidate
    if previous and previous.poll() is None:
        previous.terminate()
        try:
            previous.wait(timeout=1)
        except subprocess.TimeoutExpired:
            previous.kill()
            previous.wait()

delay = QTimer()
delay.setSingleShot(True)
delay.timeout.connect(update)
watcher.directoryChanged.connect(lambda _: delay.start(150))
# Some removable FUSE volumes do not forward inotify events.
timer = QTimer()
timer.timeout.connect(update)
timer.start(4000)
update()
app.exec()
PANEL_BACKGROUND
    # Keep localized labels, icons, links and actions. Override only this
    # session's exact browser desktop IDs, never the package's original.
    for id in chromium brave-browser brave-browser-stable brave-browser-beta brave-browser-nightly \
              vivaldi vivaldi-stable vivaldi-snapshot; do
      entry="/usr/share/applications/$id.desktop"
      [ -f "$entry" ] || continue
      case "$id" in
        chromium) package=chromium; command='(/usr/bin/)?chromium|/usr/lib/chromium/chromium' ;;
        brave-browser|brave-browser-stable)
          package=brave-browser; command='(/usr/bin/)?brave-browser(-stable)?|/opt/brave[.]com/brave/brave(-browser)?' ;;
        brave-browser-beta|brave-browser-nightly)
          package=$id; command="(/usr/bin/)?$id|/opt/brave[.]com/brave-${id##*-}/brave(-browser)?" ;;
        vivaldi|vivaldi-stable)
          package=vivaldi-stable; command='(/usr/bin/)?vivaldi(-stable)?|/opt/vivaldi/vivaldi(-bin)?' ;;
        vivaldi-snapshot)
          package=$id; command='(/usr/bin/)?vivaldi-snapshot|/opt/vivaldi-snapshot/vivaldi-(snapshot|bin)' ;;
      esac
      if [ -x /tmp/luminux-browser ]; then
        launcher="/tmp/luminux-browser --browser=$package"
      elif [ -x "$cf/bin/luminux-browser" ]; then
        launcher="$cf/bin/luminux-browser --browser=$package"
      elif [ "$id" = chromium ] && [ -x "$cf/bin/luminux-chromium" ]; then
        launcher="$cf/bin/luminux-chromium"
      else
        continue
      fi
      sed -E "s@^Exec=\"?($command)\"?([[:space:]]|$)@Exec=$launcher @" \
        "$entry" > "/tmp/luminux-share/applications/$id.desktop"
    done
    # The LXQt menu filters out OnlyShowIn=Cutefish entries even on a
    # composite XDG_CURRENT_DESKTOP. Use distinct IDs for session-only
    # copies, so neither the native symlinks nor other desktops change.
    for source in /opt/luminux-cutefish/current/launchers/*.desktop; do
      [ -f "$source" ] || continue
      if [ "${source##*/}" = cutefish-settings.desktop ] && [ -x /tmp/cutefish-settings ]; then
        sed -e '/^OnlyShowIn=/d' -e 's|^Exec=.*|Exec=/tmp/cutefish-settings -m appearance|' "$source" > /tmp/luminux-share/applications/luminux-panel-cutefish-settings.desktop
      else
        # Reuse each rewritten session launcher for both desktop menus.
        client=/tmp/luminux-share/applications/${source##*/}
        if [ -f "$client" ]; then source=$client; fi
        sed '/^OnlyShowIn=/d' "$source" > "/tmp/luminux-share/applications/luminux-panel-${source##*/}"
      fi
    done
    start_cutefish_services
    lxqt-panel &
    sleep 2
    kill -0 "$manager" || { echo "Cutefish desktop failed to start." >&2; exit 1; }
    cutefish-terminal &
    while kill -0 "$server" 2>/dev/null; do
      if [ -f /tmp/cutefish-logout ] && [ ! -L /tmp/cutefish-logout ]; then
        cutefish_logout
      fi
      sleep .5
    done
    wait "$server"
    exit $?
  fi
  pcmanfm-qt --desktop --profile=lxqt &
  lxqt-panel &
  sleep 1
  qterminal &
  wait "$server"
  exit $?
fi
dbus-run-session -- /bin/sh -ec '
  openbox &
  pcmanfm-qt --desktop --profile=lxqt &
  qterminal &
  exec lxqt-panel
'
