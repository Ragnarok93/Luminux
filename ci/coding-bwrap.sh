#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Private Linux ARM64 helper for Codex in a process-only procfs session.
# Run from the repository root on a native ARM64 Docker host.
set -euo pipefail
umask 022
version=0.13.1
archive="bubblewrap-$version.tar.xz"
url="https://github.com/containers/bubblewrap/releases/download/v$version/$archive"
sha=0e85c8702248b8dd64144f594147553650cdd0e4c951690345faace79c217c4d
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/src" "$work/out"
here=$(cd "$(dirname "$0")" && pwd)
if [[ -f "$here/$archive" ]]; then
    cp "$here/$archive" "$work/src/$archive"
else
    curl --proto '=https' --proto-redir '=https' --fail --show-error --location \
         --retry 4 --max-time 180 "$url" -o "$work/src/$archive"
fi
(cd "$work/src" && printf '%s  %s\n' "$sha" "$archive" | sha256sum --check)
cp "$here/coding-bwrap.sh" "$work/src/"

# In 0.13.1 only map_root consumes the two overflow IDs, and neither
# write_uid_gid_map caller requests it. Retain the full upstream checks
# for that branch. No invented IDs, host sysctl access or sandbox flags.
sed 's/^$/ /' > "$work/src/process-only-proc.patch" <<'PATCH'
--- a/bubblewrap.c
+++ b/bubblewrap.c
@@ -869,4 +869,6 @@
 }

+static void read_overflowids (void);
+
 static void
 write_uid_gid_map (uid_t sandbox_uid,
@@ -892,4 +894,8 @@
     die_with_error ("open /proc/%s failed", dir);

+  /* Luminux, 2026-12-29: process-only procfs does not expose sysctls. */
+  if (map_root)
+    read_overflowids ();
+
   if (map_root && parent_uid != 0 && sandbox_uid != 0)
     uid_map = xasprintf ("0 %d 1\n"
@@ -1439,3 +1445,4 @@
-            static const char *const devnodes[] = { "null", "zero", "full", "random", "urandom", "tty" };
+            /* Only devices available in the private Luminux guest. */
+            static const char *const devnodes[] = { "null", "zero", "random", "urandom" };
             for (i = 0; i < N_ELEMENTS (devnodes); i++)
               {
@@ -2932,6 +2939,4 @@
      (i.e. CAP_SYS_ADMIN), so take lots of care. */

-  read_overflowids ();
-
   argv0 = argv[0];

PATCH

cat > "$work/src/build.sh" <<'BUILD'
#!/bin/sh
set -eu
export LC_ALL=C
export CFLAGS="-O2 -fstack-protector-strong -D_FORTIFY_SOURCE=3"
export LDFLAGS="-Wl,-z,relro,-z,now"
tar -xJf /src/bubblewrap-0.13.1.tar.xz --strip-components=1 --no-same-owner
patch --batch --fuzz=0 -p1 < /src/process-only-proc.patch
meson setup out --buildtype=release -Db_pie=true -Dselinux=enabled \
    -Dtests=false -Dman=disabled -Dbash_completion=disabled -Dzsh_completion=disabled
meson compile -C out bwrap
strip --strip-unneeded out/bwrap
readelf -h out/bwrap | grep -E 'Machine: +AArch64'
readelf -d out/bwrap | grep NEEDED
./out/bwrap --version | grep -Fx 'bubblewrap 0.13.1'
BUILD

# No source checkout, credentials, host devices or elevated capabilities
# are passed into the container. Build and run the helper unprivileged.
docker run --rm --platform linux/arm64 \
    --volume "$work/src:/src:ro" --volume "$work/out:/export" \
    debian:13-slim /bin/sh -ec '
        test "$(dpkg --print-architecture)" = arm64
        apt-get update -qq
        apt-get install -qy --no-install-recommends gcc libc6-dev libcap-dev libselinux1-dev \
            meson ninja-build pkg-config patch xz-utils util-linux
        install -d -o nobody -m 0700 /work
        cd /work
        runuser -u nobody -- env HOME=/work sh /src/build.sh
        install -m 0755 out/bwrap /export/bwrap
        install -m 0644 COPYING /export/COPYING
    '
cat > "$work/out/NOTICE.txt" <<NOTICE
Bubblewrap $version for Linux ARM64
Copyright (C) 2016 Alexander Larsson and contributors
Includes portions copyright (C) 1993 Rick Sladkey and
copyright (C) 2017, 2018, 2019 Giuseppe Scrivano.
Distributed under GNU LGPL version 2.1 or later, without warranty.
See COPYING and the original source for the full license and notices.

Source $url
SHA-256 $sha
Luminux modification, 2026-12-29
Read overflow UID and GID only when mapping root requires those values.
Restrict the sandbox device list to null, zero, random and urandom.
All namespace, mount and privilege checks remain unchanged.

The src folder includes the original release, source patch and scripts.
To rebuild from this folder on an ARM64 Docker host run
bash src/coding-bwrap.sh
The build uses Debian 13 with system glibc, libcap and libselinux.
NOTICE

mkdir -p build/coding/src
install -m 0755 "$work/out/bwrap" build/coding/
install -m 0644 "$work/out/COPYING" "$work/out/NOTICE.txt" build/coding/
install -m 0644 "$work/src/"* build/coding/src/
