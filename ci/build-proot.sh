#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Linux ARM64 test build of a pinned Android runtime, including its loader.
set -euo pipefail
source "$(dirname "$0")/../tools/proot-sources.sh"
fetch() {
    curl -fsSL --retry 3 "$3" -o "$1.tar.gz"
    echo "$2  $1.tar.gz" | sha256sum -c -
    mkdir "$1"
    tar xzf "$1.tar.gz" --strip-components=1 -C "$1"
}
fetch_proot "$1"
mkdir -p "$1/src/linux"
curl -fsSL --retry 6 https://raw.githubusercontent.com/aosp-mirror/platform_bionic/731631f300090436d7f5df80d50b6275c8c60a93/libc/kernel/uapi/linux/ashmem.h -o "$1/src/linux/ashmem.h"
sed -i '1i#include <string.h>' "$1/src/extension/ashmem_memfd/ashmem_memfd.c"
make -C "$1/src" -j2 CC=clang LD="clang -fuse-ld=lld" \
    CPPFLAGS="-D_FILE_OFFSET_BITS=64 -D_GNU_SOURCE -I. -Wno-error=implicit-function-declaration" \
    PROOT_UNBUNDLE_LOADER="$PWD/$1/src/loader" proot loader
