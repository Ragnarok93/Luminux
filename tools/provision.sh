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
  *:lxqt|debian:cutefish|debian:xfce|ubuntu:xfce|debian:plasma|ubuntu:plasma) ;;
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
  if [ "$environment" = cutefish ]; then
    # Debian supplies the Wayland session and shared libraries. Installing
    # the full desktop metapackage would replace os-release and pull in a
    # display manager, host services and a conflicting PulseAudio provider.
    set -- "$@" ca-certificates curl gpg busybox labwc qt6-wayland qt6-svg-plugins layer-shell-qt \
      lxqt-panel lxqt-themes breeze-icon-theme wlr-randr wayland-utils wl-clipboard xwayland libgbm1 swaybg \
      libegl1 libgles2 libheif1 libtiff6 libwayland-egl1 libwebpdemux2 libxkbcommon0 libicu76 \
      libabsl20240722 libharfbuzz-subset0 libhwy1t64 liblcms2-2 libopenjp2-7 libpipewire-0.3-0t64 \
      libseat1 libinput10 libpam0g libxcb-composite0 libxcb-shape0 libarchive13t64 libfuse3-4 liblzfse1 libmtp9t64 libsmbclient0 libssh-4 libzip5 libfile-mimeinfo-perl
  elif [ "$environment" = lxqt ]; then
    set -- "$@" openbox lxqt-session lxqt-panel lxqt-themes pcmanfm-qt qterminal breeze-icon-theme
    if [ "$profile" = debian ]; then set -- "$@" qt6-svg-plugins labwc qt6-wayland layer-shell-qt wlr-randr wayland-utils wl-clipboard xwayland libgbm1; fi
  elif [ "$environment" = plasma ]; then
    set -- "$@" openbox plasma-desktop plasma-workspace breeze breeze-icon-theme dolphin konsole
    if [ "$profile" = debian ]; then set -- "$@" qt6-svg-plugins; fi
  else
    set -- "$@" openbox xfce4-panel xfce4-settings xfce4-appfinder xfce4-terminal xfdesktop4 thunar adwaita-icon-theme
  fi
  refresh_apt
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
  install_apt --no-install-recommends "$@"
  if [ "$environment" = cutefish ]; then
    (
      # APT gets one source and a new lists directory. Never add the nightly
      # archive to normal Debian upgrades or trust its key for other sources.
      work=$(mktemp -d /tmp/cutefish.XXXXXXXX)
      cd "$work"
      mkdir -p lists/partial
      mkdir -m 700 gnupg
      export GNUPGHOME="$work/gnupg"
      url=https://download.cutefish.org/debian
      fingerprint=5F527F0CB9764BA0AF99BAE5F4A430BC9E1091A7
      curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-time 45 --max-filesize 1048576 \
        "$url/cutefish.asc" -o cutefish.asc
      gpg --batch --no-options --with-colons --show-keys cutefish.asc > keys
      primary=$(awk -F: '$1=="pub" { p=1 } $1=="fpr" && p { print $10; p=0 }' keys)
      [ "$primary" = "$fingerprint" ] || { echo "Unexpected Cutefish signing key." >&2; exit 1; }
      echo "deb [arch=arm64 signed-by=$work/cutefish.asc,$fingerprint] $url trixie-nightly main" > sources.list
      nightly update
      grep -Fx 'Origin: Cutefish' lists/*_InRelease
      grep -Fx 'Codename: trixie-nightly' lists/*_InRelease
      set -- cutefish-compositor cutefish-toolkit cutefish-framework cutefish-filemanager cutefish-terminal \
        cutefish-text-editor cutefish-calculator cutefish-icon-theme cutefish-wallpapers
      download_nightly "$@"
      # Unpack the authenticated application payloads together, without
      # installing service units, running scripts or replacing distro files.
      base=/opt/luminux-cutefish
      mkdir -p "$base"
      bundle=$(mktemp -d "$base/nightly.XXXXXXXX")
      trap 'if [ -n "$bundle" ]; then rm -rf -- "$bundle"; fi' EXIT
      for package do
        archive=$(echo "$archive_dir/${package}_"*.deb)
        [ -f "$archive" ] && [ "$(dpkg-deb -f "$archive" Package)" = "$package" ] || exit 1
        case "$(dpkg-deb -f "$archive" Architecture)" in arm64|all) ;; *) exit 1 ;; esac
        dpkg-deb -f "$archive" Package Version | tee -a "$bundle/packages"
        # GNU tar failed restoring directory modes in the ARM64 PRoot
        # test. Check decompression and BusyBox extraction separately.
        dpkg-deb --fsys-tarfile "$archive" > payload.tar
        if [ "$package" = cutefish-compositor ]; then
          # Only shell data and notices. The staged executable is built from
          # pinned source in Actions and never installs a display manager.
          (umask 022; busybox tar -xf payload.tar -C "$bundle" ./usr/share/cutefish-compositor/shell ./usr/share/doc/cutefish-compositor)
          test -f "$bundle/usr/share/cutefish-compositor/shell/application-missing.svg"
        else
          (umask 022; busybox tar -xf payload.tar -C "$bundle")
        fi
        rm -f payload.tar
      done
      # Cutefish resolves applications through fixed directories and some
      # launchers hardcode /usr/bin. Keep relocated entries in the bundle.
      mkdir "$bundle/launchers"
      for app in filemanager terminal text-editor calculator; do
        entry="cutefish-$app.desktop"
        source="$bundle/usr/share/applications/$entry"
        if [ -f "$source" ]; then
          sed -E '/^(OnlyShowIn|NotShowIn)=/d
            /^\[Desktop Entry\]$/a OnlyShowIn=Cutefish;
            s@^(Exec|TryExec)=(/usr/bin/)?cutefish-@\1=/opt/luminux-cutefish/current/usr/bin/cutefish-@' "$source" > "$bundle/launchers/$entry"
        fi
        binary="$bundle/usr/bin/cutefish-$app"
        test -x "$binary"
        LD_LIBRARY_PATH="$bundle/usr/lib/aarch64-linux-gnu" ldd "$binary" > links
        if grep 'not found' links; then echo "Missing Cutefish library for $app." >&2; exit 1; fi
      done
      touch "$bundle/.luminux-bundle"
      chmod 755 "$bundle"
      old=$(readlink "$base/current" || true)
      ln -s "${bundle##*/}" "$bundle.link"
      mv -Tf "$bundle.link" "$base/current"
      bundle=
      if [ "${#old}" -eq 16 ] && echo "$old" | grep -Eq '^nightly[.][a-zA-Z0-9]{8}$' &&
         [ ! -L "$base/$old" ] && [ -f "$base/$old/.luminux-bundle" ]; then
        rm -rf -- "$base/$old"
      fi
    )
  fi
  # A preexisting account (e.g. ubuntu) owns UID 1000 on some images.
  # PRoot uses this UID and HOME explicitly. Do not renumber or delete it.
  if ! getent passwd 1000 >/dev/null; then
    if ! getent group 1000 >/dev/null; then setup_account groupadd -g 1000 luminux; fi
    setup_account useradd -M -N -u 1000 -g 1000 -d /home/luminux -s /bin/sh luminux
  fi
  test -x /usr/bin/Xtigervnc
fi
mkdir -p /home/luminux /dev/shm /dev/dri
dbus-uuidgen --ensure
case "$environment" in
  cutefish) test -x /usr/bin/lxqt-panel; echo "Cutefish compatibility preview installed." ;;
  lxqt) test -x /usr/bin/lxqt-panel; echo "LXQt packages installed." ;;
  xfce) test -x /usr/bin/xfce4-panel; echo "Xfce packages installed." ;;
  plasma) test -x /usr/bin/plasmashell; test -x /usr/bin/konsole; echo "KDE Plasma packages installed." ;;
esac
