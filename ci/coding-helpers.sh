#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
bash ci/coding-bwrap.sh
gcc -O2 -Wall -Werror -shared -fPIC -Wl,-z,max-page-size=16384,-z,relro,-z,now \
    tools/coding-identity.c -o build/coding/coding-identity.so -ldl
gcc -O2 -Wall -Werror -shared -fPIC -Wl,-z,max-page-size=16384,-z,relro,-z,now \
    tools/kvm-device.c -o build/coding/kvm-device.so -ldl
