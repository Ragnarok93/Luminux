#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Disposable Actions runner only. No Android install, user app or published binaries.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(uname -m) == aarch64 && $EUID != 0 ]]
base=https://objectstorage.eu-frankfurt-1.oraclecloud.com/n/frkl6trjljgg/b/darlinghq/o/nightly/20261229/darling-20261229-cca9d807b4
work="$RUNNER_TEMP/darling-archives"
mkdir -m700 "$work"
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
)
