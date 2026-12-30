#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Disposable Actions runner only. No Android install, user app or published binaries.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(uname -m) == aarch64 && $EUID != 0 ]]
work=$(mktemp -d)
export HOME="$work/home"
mkdir "$HOME"
PYTHONPATH=app/src/main/assets python3 - "$RUNNER_TEMP/darling-archives" <<'PY'
from pathlib import Path
import sys
import darwin_install
darwin_install.install(Path(sys.argv[1]))
PY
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
