#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# This file is installed only in the persistent ARM64 guest. The privileged
# service validates admin verbs separately. Ordinary users launch apps directly.
set -eu
exec /usr/bin/python3 -I /usr/local/lib/kvm_fex.py "$@"
