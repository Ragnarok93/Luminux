#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Disposable Actions runner only. No Android install, user app or published binaries.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(uname -m) == aarch64 && $EUID != 0 ]]
base=https://objectstorage.eu-frankfurt-1.oraclecloud.com/n/frkl6trjljgg/b/darlinghq/o/nightly/20261229/darling-20261229-cca9d807b4
work=$(mktemp -d)
export HOME="$work/home"
mkdir "$HOME"
for part in host-arm64 macho; do
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 --max-filesize 349180696 \
        "$base-$part.tar.xz" -o "$work/$part.tar.xz"
done
(
    cd "$work"
    sha256sum -c <<'SUMS'
ac5e64ade28609e6497cae10169c0741d85f5234c27809b71970b0d04f5c39de  host-arm64.tar.xz
4ef13a7d0c610100b8236fbc8121c32bbc692256d097f4dc7d6b335d5dce37b5  macho.tar.xz
SUMS
    # Pinned upstream distribution, including guest-only filesystem links.
    # Strip privilege bits before any use, never follow links with chmod.
    umask 077
    for part in host-arm64 macho; do
        tar --no-same-permissions --no-same-owner -xJf "$part.tar.xz"
    done
    find opt/darling -type f -perm /6000 -exec chmod ug-s {} +
    test -z "$(find opt/darling -type f -perm /6000 -print -quit)"
)
# Use the upstream location in this throwaway runner. The runner user
# owns this empty directory and is the only one to handle the files.
test ! -e /opt/darling
sudo install -d -m 700 -o "$(id -u)" -g "$(id -g)" /opt/darling
mv "$work"/opt/darling/* /opt/darling/
python3 - "$work" <<'PY'
from pathlib import Path
import runpy, sys
runpy.run_path("tools/check-profile.py")["stage_arm64_app"](Path(sys.argv[1]))
PY
guest() {
    timeout -k 5 120 setpriv --no-new-privs python3 app/src/main/assets/darwin_runtime.py "$@"
}
guest check
test ! -e "$HOME/.luminux-darwin"
guest inspect "$work/ReefFixture.app"
trap 'guest shutdown || true' EXIT
launch() {
    local result=0
    guest launch "$work/ReefFixture.app" || result=$?
    echo "ARM64 Mach-O exited with $result (expected 37)"
    test "$result" = 37
    guest check | grep -F "session running"
}
launch
pid=$(cat "$HOME/.luminux-darwin/.init.pid")
launch
test "$pid" = "$(cat "$HOME/.luminux-darwin/.init.pid")"
guest shutdown
guest check | grep -F "session stopped"
launch
guest shutdown
guest check | grep -F "session stopped"
trap - EXIT
