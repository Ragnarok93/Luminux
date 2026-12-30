#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Exercise Darling's unmodified Linux launcher without installing a privileged
# binary, starting its server, or downloading a Mach-O system image.
set -euo pipefail
src=$(realpath "${1:?expected the pinned Darling checkout}")
revision=48a64ebce53abd17f7eb32f89039c39b20c6a627
[[ $(git -C "$src" rev-parse HEAD) == "$revision" && $EUID != 0 ]]
out=${RUNNER_TEMP:?}/darling-check
mkdir -m 700 "$out" "$out/bin"
cd "$src"
cmake -P tests/android-layout.cmake

# Reuse the upstream header template and launcher targets from src/startup.
# The full project also configures unrelated SDK and server submodules.
cat > "$out/configure.cmake" <<'CMAKE'
configure_file(src/include/darling-config.h.in "${CMAKE_INSTALL_PREFIX}/darling-config.h")
CMAKE
cmake -DCMAKE_INSTALL_PREFIX="$out" -DCMAKE_INSTALL_LIBDIR=lib \
    -DGIT_BRANCH=HEAD -DGIT_COMMIT_HASH="$revision" -P "$out/configure.cmake"
flags=(-std=gnu11 -D_GNU_SOURCE -DMLDR_BUILD -I"$out" -Isrc/startup)
gcc "${flags[@]}" src/startup/{darling,launcher-*,muvm-trampoline}.c -lutil -o "$out/bin/darling"
gcc "${flags[@]}" tests/launcher/status.c src/startup/launcher-{status,mode}.c -o "$out/status-test"
python3 tests/launcher/status-json.py "$out/status-test"

env -i PATH=/usr/bin:/bin HOME="$out" DPREFIX="$out/prefix" DARLING_NONROOT=1 \
    "$out/bin/darling" status --json > "$out/status.json"
python3 - "$out" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
facts = json.loads((root / "status.json").read_text())
assert facts["schema"] == 1
assert facts["darling"]["install_prefix"] == str(root)
assert facts["darling"]["setuid"] is False
assert facts["mode"]["selected"] == "nonroot"
assert facts["mode"]["privilege"] == "unprivileged"
assert facts["prefix"]["path"] == str(root / "prefix")
assert facts["prefix"]["state"] == "absent" and not (root / "prefix").exists()
assert facts["image"]["exists"] is False and facts["image"]["slices"] == []
assert facts["container"]["running"] is False
print("Verified unprivileged Darling status with no installed image or prefix")
PY
