set -eu
apk update
apk add --no-cache tigervnc xauth xkeyboard-config xkbcomp font-dejavu dbus dbus-x11 openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icons
if ! id luminux >/dev/null 2>&1; then adduser -D -H -u 1000 -h /home/luminux luminux; fi
mkdir -p /home/luminux
dbus-uuidgen --ensure
echo "LXQt packages installed."
