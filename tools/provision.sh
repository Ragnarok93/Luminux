set -eu
if [ -z "${cached:-}" ]; then apk update; fi
set -- labwc qt6-qtwayland wlr-randr wayland-utils layer-shell-qt tigervnc xauth xkeyboard-config xkbcomp font-dejavu dbus dbus-x11 openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icons pulseaudio pulseaudio-utils mesa-utils mesa-dri-gallium vulkan-loader vulkan-tools mesa-vulkan-swrast libxshmfence libxxf86vm libelf
set -- "$@" wl-clipboard xclip xrandr
if apk search -x lxqt-qtplugin | grep -q '^lxqt-qtplugin-'; then set -- "$@" lxqt-qtplugin; fi
apk add "$@"
if ! id luminux >/dev/null 2>&1; then adduser -D -H -u 1000 -h /home/luminux luminux; fi
mkdir -p /home/luminux /dev/dri /dev/shm
dbus-uuidgen --ensure
echo "LXQt packages installed with X11 and Wayland support."
