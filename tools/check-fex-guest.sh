#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run only as the ordinary luminux user inside a disposable full-system guest.
set -eu
test "$(id -un)" = luminux
test "$(dpkg --print-architecture)" = arm64
test "$(getconf PAGESIZE)" = 4096
grep -q 'luminux.uid=' /proc/cmdline
test ! -e /usr/bin/hello
service=/usr/local/sbin/luminux-services
fex=/usr/local/sbin/kvm-fex
sudo -n "$service" fex setup
"$fex" status
sudo -n "$service" fex install hello
"$fex" list | grep '^hello '
test "$(LC_ALL=C "$fex" run hello)" = 'Hello, world!'
test "$(LC_ALL=C /usr/bin/hello)" = 'Hello, world!'
sudo -n "$service" fex remove hello
test ! -e /usr/bin/hello
"$fex" status
echo LUMINUX_GUEST_FEX_AMD64
