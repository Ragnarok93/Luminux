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
      libical3t64 tzdata libmpv2 libcrypt1 libxcursor1 libva2 libavcodec61 libavformat61 libavutil59 libswscale8 \
      python3-pyqt6 7zip libglib2.0-bin qtwayland5 libqt6printsupport6 libhunspell-1.7-0 libqalculate23 libgtk-3-0t64 liblxqt2 \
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
  if [ "$environment" = cutefish ]; then
    # Request Debian's signed AppStream artwork for this setup only.
    # Keep the private dpkg configuration if hard links are unavailable.
    export APT_CONFIG=/tmp/luminux-apt.conf
    cat >> "$APT_CONFIG" <<'ICONS'
Acquire::IndexTargets::deb::LuminuxIcons {
    MetaKey "$(COMPONENT)/dep11/icons-64x64.tar";
    ShortDescription "App icons";
    Description "$(RELEASE)/$(COMPONENT) App icons";
    KeepCompressed "true";
    KeepCompressedAs "gz";
    Optional "true";
};
ICONS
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
        cutefish-text-editor cutefish-calculator cutefish-icon-theme cutefish-wallpapers \
        cutefish-core cutefish-settings cutefish-calendar cutefish-clock cutefish-system-monitor cutefish-preview cutefish-video-player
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
        elif [ "$package" = cutefish-core ]; then
          # Only the unprivileged preference service. Do not activate
          # system services, a login manager, polkit or the host session.
          (umask 022; busybox tar -xf payload.tar -C "$bundle" ./usr/bin/cutefish-services ./usr/share/doc/cutefish-core)
          if busybox tar -tf payload.tar | grep -q '^\./usr/share/cutefish-services/'; then
            (umask 022; busybox tar -xf payload.tar -C "$bundle" ./usr/share/cutefish-services)
          fi
        else
          (umask 022; busybox tar -xf payload.tar -C "$bundle")
        fi
        rm -f payload.tar
      done
      # Cutefish resolves applications through fixed directories and some
      # launchers hardcode /usr/bin. Keep relocated entries in the bundle.
      mkdir "$bundle/launchers"
      # Keep the nightly translations and artwork, with the APK's pinned
      # Settings and Files clients for host integration and sidebar actions.
      install -m 755 /tmp/cutefish-settings "$bundle/usr/bin/cutefish-settings"
      install -m 755 /tmp/cutefish-filemanager "$bundle/usr/bin/cutefish-filemanager"
      # Copy, move, undo and Trash are handled by a separate per-user
      # service. Verify it along with the visible client before switching
      # bundles. The original D-Bus activation file assumes /usr/libexec.
      operations="$bundle/usr/libexec/cutefish-filemanager-daemon"
      test -x "$operations" || { echo "Missing Cutefish file operations service." >&2; exit 1; }
      LD_LIBRARY_PATH="$bundle/usr/lib/aarch64-linux-gnu" ldd "$operations" > links
      if grep 'not found' links; then echo "Missing file operations library." >&2; exit 1; fi
      for app in filemanager terminal text-editor calculator clock calendar preview settings system-monitor video-player services; do
        entry="cutefish-$app.desktop"
        source="$bundle/usr/share/applications/$entry"
        if [ "$app" != services ]; then
          test -f "$source"
          sed -E '/^(OnlyShowIn|NotShowIn)=/d
            /^\[Desktop Entry\]$/a OnlyShowIn=Cutefish;
            /^Exec=(\/usr\/bin\/)?cutefish-settings$/s/$/ -m appearance/
            s@^(Exec|TryExec)=(/usr/bin/)?cutefish-@\1=/opt/luminux-cutefish/current/usr/bin/cutefish-@' "$source" > "$bundle/launchers/$entry"
        fi
        binary="$bundle/usr/bin/cutefish-$app"
        test -x "$binary"
        LD_LIBRARY_PATH="$bundle/usr/lib/aarch64-linux-gnu" ldd "$binary" > links
        if grep 'not found' links; then echo "Missing Cutefish library for $app." >&2; exit 1; fi
      done
      # Stage a small signed Debian catalog offline. Extract only the
      # selected programs and notices. No add-on package scripts run.
      mkdir -p "$bundle/store" "$work/debian"
      work="$work/debian"
      cd "$work"
      set -- featherpad qps qalculate-qt sgt-puzzles
      download_archives apt-get "$@"
      for package do
        archive=$(echo "$archive_dir/${package}_"*.deb)
        test -f "$archive"
        test "$(dpkg-deb -f "$archive" Package)" = "$package"
        test "$(dpkg-deb -f "$archive" Architecture)" = arm64
        dpkg-deb -f "$archive" Package Version >> "$bundle/packages"
        dpkg-deb --fsys-tarfile "$archive" > payload.tar
        mkdir unpack
        (umask 022; busybox tar -xf payload.tar -C unpack)
        cp -R "unpack/usr/share/doc/$package" "$bundle/usr/share/doc/"
        programs="bin/$package"
        if [ "$package" = sgt-puzzles ]; then
          programs="games/sgt-solo games/sgt-mines games/sgt-net games/sgt-bridges games/sgt-fifteen games/sgt-flood"
        fi
        for program in $programs; do
          id=${program##*/}
          mkdir "$bundle/store/$id"
          install -m 755 "unpack/usr/$program" "$bundle/store/$id/app"
          ldd "$bundle/store/$id/app" > links
          if grep 'not found' links; then echo "Missing App Store library for $id." >&2; exit 1; fi
          for icon in "unpack/usr/share/icons/hicolor/scalable/apps/$id.svg" \
            "unpack/usr/share/icons/hicolor/48x48/apps/$id.png" "unpack/usr/share/pixmaps/$id.png"; do
            if [ -f "$icon" ]; then cp "$icon" "$bundle/store/$id/icon.${icon##*.}"; break; fi
          done
        done
        rm -rf unpack payload.tar
      done
      cat > "$bundle/store/catalog.json" <<'CATALOG'
[
  {"id":"featherpad","name":"FeatherPad","description":"Edit text and source code in tabs.","category":"Productivity","icon":"accessories-text-editor"},
  {"id":"qalculate-qt","name":"Qalculate!","description":"Evaluate formulas and convert units.","category":"Productivity","icon":"accessories-calculator"},
  {"id":"qps","name":"Qps","description":"Inspect running processes and resource use.","category":"Utilities","icon":"utilities-system-monitor"},
  {"id":"sgt-solo","name":"Solo","description":"Solve number placement puzzles.","category":"Games","icon":"applications-games"},
  {"id":"sgt-mines","name":"Mines","description":"Mark hidden mines using numbered clues.","category":"Games","icon":"applications-games"},
  {"id":"sgt-net","name":"Net","description":"Rotate tiles to connect every terminal.","category":"Games","icon":"applications-games"},
  {"id":"sgt-bridges","name":"Bridges","description":"Link islands with the right number of bridges.","category":"Games","icon":"applications-games"},
  {"id":"sgt-fifteen","name":"Fifteen","description":"Slide tiles into numerical order.","category":"Games","icon":"applications-games"},
  {"id":"sgt-flood","name":"Flood","description":"Fill the board with one color in as few moves as possible.","category":"Games","icon":"applications-games"}
]
CATALOG
      install -m 755 /tmp/cutefish-chromium.py "$bundle/usr/bin/luminux-chromium"
      install -m 755 /tmp/cutefish-chromium.py "$bundle/usr/bin/luminux-browser"
      install -m 755 /tmp/cutefish-store.py "$bundle/usr/bin/luminux-store"
      install -m 644 /tmp/brave.svg "$bundle/usr/bin/brave.svg"
      install -Dm 644 /tmp/COPYING-WhiteSur.txt "$bundle/usr/share/doc/whitesur-icons/COPYING"
      python3 -c 'from PyQt6 import QtWidgets'
      python3 "$bundle/usr/bin/luminux-store" --index "$bundle/store"
      cat > "$bundle/store/luminux-store.svg" <<'ICON'
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="tile" x1="0" y1="0" x2="0" y2="1">
      <stop stop-color="#a490ff"/><stop offset="1" stop-color="#5a38bd"/>
    </linearGradient>
  </defs>
  <rect x="1" y="1" width="126" height="126" rx="32" fill="url(#tile)"/>
  <path d="M45 48V39a19 19 0 0 1 38 0v9" stroke="white" stroke-width="8" fill="none"/>
  <path d="M30 46Q31 41 37 41H91Q97 41 98 46L104 94Q105 105 94 105H34Q23 105 24 94Z" fill="white"/>
  <path d="M64 57V88M49 73L64 88 79 73" fill="none" stroke="#7255d6" stroke-width="8"
        stroke-linejoin="round" stroke-linecap="round"/>
</svg>
ICON
      cat > "$bundle/launchers/luminux-store.desktop" <<'STORE'
[Desktop Entry]
Type=Application
OnlyShowIn=Cutefish;
Name=App Store
Icon=/opt/luminux-cutefish/current/store/luminux-store.svg
Exec=/opt/luminux-cutefish/current/usr/bin/luminux-store
Categories=System;PackageManager;
Terminal=false
STORE
      # Some native components look only under /usr/share. Leave real
      # distro directories, custom links and user preferences alone.
      for resource in cutefish-settings cutefish-services backgrounds/cutefishos; do
        destination="/usr/share/$resource"
        if [ -d "$bundle/usr/share/$resource" ] && [ ! -e "$destination" ] && [ ! -L "$destination" ]; then
          mkdir -p "${destination%/*}"
          ln -sT "$base/current/usr/share/$resource" "$destination"
        fi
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
    if [ "${include_reef:-on}" = on ]; then
      echo "Installing Reef and its ARM64 dependencies from Cutefish."
      # The nested setup subshell used cache rounds 2 and 3.
      if [ "$luminux_cache_round" -lt 3 ]; then luminux_cache_round=3; fi
      reef_sync install
    fi
    if [ "${include_windows:-on}" = on ]; then
      echo "Installing Windows Apps with Hangover, FEX and Wine Mono."
      # Rounds 1–3 belong to desktop setup and 4–7 to Reef, if selected.
      windows_sync install 7
    fi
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
