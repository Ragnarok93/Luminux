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
case "$environment" in lxqt|xfce) ;; *) exit 64 ;; esac

if [ "$profile" = alpine ]; then
  if [ -z "${cached:-}" ]; then apk update; fi
  set -- tigervnc xauth xkeyboard-config xkbcomp font-dejavu dbus dbus-x11 pulseaudio pulseaudio-utils mesa-utils mesa-dri-gallium vulkan-loader vulkan-tools mesa-vulkan-swrast libxshmfence libxxf86vm libelf xclip xrandr
  if [ "$environment" = lxqt ]; then
    set -- "$@" labwc qt6-qtwayland wlr-randr wayland-utils layer-shell-qt openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icons wl-clipboard
    if apk search -x lxqt-qtplugin | grep -q '^lxqt-qtplugin-'; then set -- "$@" lxqt-qtplugin; fi
  else
    set -- "$@" openbox xfce4-panel xfce4-settings xfce4-appfinder xfce4-terminal xfdesktop thunar adwaita-icon-theme
  fi
  apk add "$@"
  if ! id luminux >/dev/null 2>&1; then adduser -D -H -u 1000 -h /home/luminux luminux; fi
  mkdir -p /dev/dri
else
  # Package installation runs under PRoot's simulated root in both modes.
  # Leave existing service policies in place. On minimal Ubuntu images,
  # prevent post-install scripts starting daemons outside a desktop session.
  export DEBIAN_FRONTEND=noninteractive
  set -- tigervnc-standalone-server tigervnc-common xauth x11-xkb-utils xkb-data x11-xserver-utils xclip fonts-dejavu-core dbus dbus-x11 pulseaudio pulseaudio-utils libgl1-mesa-dri mesa-utils mesa-vulkan-drivers vulkan-tools passwd
  if [ "$environment" = lxqt ]; then
    set -- "$@" openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icon-theme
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
mkdir -p /home/luminux /dev/shm
dbus-uuidgen --ensure
case "$environment" in
  lxqt) test -x /usr/bin/lxqt-panel; echo "LXQt packages installed." ;;
  xfce) test -x /usr/bin/xfce4-panel; echo "Xfce packages installed." ;;
esac
