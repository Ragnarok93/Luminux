set -eu
apk update
apk add --no-cache tigervnc xauth xterm xkeyboard-config xkbcomp font-dejavu dbus dbus-x11 xfwm4 xfce4-panel xfdesktop xfce4-session xfce4-terminal xfce4-settings thunar
if ! id luminux >/dev/null 2>&1; then adduser -D -u 1000 -h /home/luminux luminux; fi
dbus-uuidgen --ensure
echo "Xfce packages installed."
