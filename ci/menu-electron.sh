#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Guest fixture only. VSCodium 1.143.17232 (MIT, Electron and dependency
# notices in its application directory) stays on the disposable ARM runner.
# Never run a third-party maintainer script on the runner or ship this build.
set -euo pipefail
[[ "$EUID" -ne 0 && "${GITHUB_ACTIONS:-}" == true && "${1:-}" == /tmp/guest ]]
[[ ! -L "$1" && -d "$1/usr/share" && ! -e "$1/usr/share/codium" ]]
deb=$(mktemp)
trap 'rm -f "$deb"' EXIT
curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 --max-time 180 --max-filesize 143171636 \
    https://github.com/VSCodium/vscodium/releases/download/1.143.17232/codium_1.143.17232_arm64.deb -o "$deb"
echo "7b0c60ea1592287d44669a63ac09092790f05bbd119e3bccc3f94d7722dcef79  $deb" | sha256sum -c -
test "$(dpkg-deb -f "$deb" Architecture)" = arm64
test "$(dpkg-deb -f "$deb" Version)" = 1.143.17232
dpkg-deb --fsys-tarfile "$deb" |
    tar --extract --no-same-owner --no-same-permissions --directory "$1" \
        ./usr/share/codium ./usr/share/applications/com.visualstudio.CodeOSS.desktop
test -x "$1/usr/share/codium/codium"
test ! -u "$1/usr/share/codium/chrome-sandbox"
