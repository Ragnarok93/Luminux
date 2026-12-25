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
case "$profile:$environment" in
  *:lxqt|debian:xfce|ubuntu:xfce|debian:plasma|ubuntu:plasma) ;;
  *) echo "Unsupported desktop for this Linux release." >&2; exit 64 ;;
esac

if [ "$profile" = alpine ]; then
  if [ -z "${cached:-}" ]; then apk update; fi
  set -- tigervnc xauth xkeyboard-config xkbcomp font-dejavu dbus dbus-x11 pulseaudio pulseaudio-utils mesa-utils mesa-dri-gallium vulkan-loader vulkan-tools mesa-vulkan-swrast libxshmfence libxxf86vm libelf xclip xrandr
  set -- "$@" labwc qt6-qtwayland wlr-randr wayland-utils layer-shell-qt openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icons wl-clipboard
  if apk search -x lxqt-qtplugin | grep -q '^lxqt-qtplugin-'; then set -- "$@" lxqt-qtplugin; fi
  apk add "$@"
  if ! id luminux >/dev/null 2>&1; then adduser -D -H -u 1000 -h /home/luminux luminux; fi
else
  # Package installation runs under PRoot's simulated root in both modes.
  # Leave existing service policies in place. On minimal Ubuntu images,
  # prevent post-install scripts starting daemons outside a desktop session.
  export DEBIAN_FRONTEND=noninteractive
  set -- tigervnc-standalone-server tigervnc-common xauth x11-xkb-utils xkb-data x11-xserver-utils xclip fonts-dejavu-core dbus dbus-x11 pulseaudio pulseaudio-utils libgl1-mesa-dri mesa-utils mesa-vulkan-drivers vulkan-tools passwd
  # Runtime dependencies for the ARM64 glibc Turnip and Xclipse ICDs.
  # The distribution's Mesa supplies both Zink and the software fallback.
  set -- "$@" libxcb-dri3-0 libxcb-present0 libxcb-sync1 libxcb-randr0 libxcb-shm0 libxcb-xfixes0 \
    libxshmfence1 libxxf86vm1 libwayland-client0 libx11-xcb1 libxfixes3 libxrandr2 libdrm2 libexpat1 libelf1t64
  if [ "$environment" = lxqt ]; then
    set -- "$@" openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icon-theme
    if [ "$profile" = debian ]; then set -- "$@" qt6-svg-plugins labwc qt6-wayland layer-shell-qt wlr-randr wayland-utils wl-clipboard xwayland libgbm1; fi
  elif [ "$environment" = plasma ]; then
    set -- "$@" openbox plasma-desktop plasma-workspace breeze breeze-icon-theme dolphin konsole
    if [ "$profile" = debian ]; then set -- "$@" qt6-svg-plugins; fi
  else
    set -- "$@" openbox xfce4-panel xfce4-settings xfce4-appfinder xfce4-terminal xfdesktop4 thunar adwaita-icon-theme
  fi
  apt-get -o APT::Update::Error-Mode=any update
  policy=/usr/sbin/policy-rc.d
  policy_text='#!/bin/sh
# Luminux desktop setup
exit 101'
  is_setup_policy() {
    [ ! -L "$policy" ] && [ -f "$policy" ] && [ "$(cat "$policy")" = "$policy_text" ]
  }
  if [ ! -e "$policy" ] && [ ! -L "$policy" ]; then
    (set -C; printf '%s\n' "$policy_text" > "$policy")
  fi
  if is_setup_policy; then
    trap 'if is_setup_policy; then rm -f "$policy"; fi' EXIT
    chmod 755 "$policy"
  fi
  apt-get -o Dpkg::Use-Pty=0 -y --no-install-recommends install "$@"
  # A preexisting account (e.g. ubuntu) owns UID 1000 on some images.
  # PRoot uses this UID and HOME explicitly. Do not renumber or delete it.
  if ! getent passwd 1000 >/dev/null; then
    if ! getent group 1000 >/dev/null; then groupadd -g 1000 luminux; fi
    useradd -M -N -u 1000 -g 1000 -d /home/luminux -s /bin/sh luminux
  fi
  test -x /usr/bin/Xtigervnc
fi
mkdir -p /home/luminux /dev/shm /dev/dri
dbus-uuidgen --ensure
case "$environment" in
  lxqt) test -x /usr/bin/lxqt-panel; echo "LXQt packages installed." ;;
  xfce) test -x /usr/bin/xfce4-panel; echo "Xfce packages installed." ;;
  plasma) test -x /usr/bin/plasmashell; test -x /usr/bin/konsole; echo "KDE Plasma packages installed." ;;
esac
