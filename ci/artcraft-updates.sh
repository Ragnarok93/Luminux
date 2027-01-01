#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run only in the disposable Debian ARM64 container, before installing AniCraft.
set -euo pipefail
source tools/apt.sh
store_configure
(
    work=$(mktemp -d /tmp/repo.XXXXXXXX)
    trap 'rm -rf "$work"' EXIT
    cd "$work"
    artcraft_index
    for pkg in $(python3 -I -c 'import runpy;print(*runpy.run_path("/tmp/artcraft.py")["RELEASES"])'); do
        isolated_index apt-cache --no-all-versions show "$pkg:arm64" > metadata
        grep -Fx "Package: $pkg" metadata
        grep -Fx 'Architecture: arm64' metadata
        grep -E '^SHA256: [0-9a-f]{64}$' metadata
        grep '^Version: ' metadata
    done
    echo "Verified all ten ARM64 candidates in ArtCraft's signed APT index"
)
# Install a minimal older version in the throwaway guest. Keep the upstream
# installer tests independent of the publisher's current version.
mkdir -p /tmp/old/DEBIAN /tmp/old/usr/share/applications
printf '%s\n' 'Package: anicraft' 'Version: 0~luminux' 'Architecture: arm64' \
    'Maintainer: Test <test@example.org>' 'Description: Older package for CI' >/tmp/old/DEBIAN/control
touch /tmp/old/usr/share/applications/ai.storyteller.anicraft.desktop
dpkg-deb --build /tmp/old /tmp/old.deb
dpkg -i /tmp/old.deb
state=/var/lib/luminux-artcraft
echo '# https://getartcraft.com/apt' >/etc/apt/sources.list.d/disabled-artcraft.list
artcraft_sync check
test ! -e "$state/versions"
rm /etc/apt/sources.list.d/disabled-artcraft.list
apt-mark hold anicraft
artcraft_sync check
test ! -e "$state/versions"
apt-mark unhold anicraft
artcraft_sync check
grep '^anicraft 0~luminux ' "$state/versions"
python3 -I - <<'PY'
import runpy
api = runpy.run_path("/tmp/cutefish-store.py")
assert api["artcraft_catalog"]()["anicraft"].version == "0~luminux"
assert any(name == "anicraft" and old == "0~luminux" for name, old, new in api["update_plan"]()[0])
PY
expected=$(awk '$1=="anicraft" {print $3}' "$state/versions")
artcraft_sync update
test "$(dpkg-query -W -f='${Version}' anicraft)" = "$expected"
test -x /usr/bin/anicraft
test -x /usr/bin/zenity
runuser -u studio -- /usr/bin/python3 -I /tmp/artcraft_launch.py --sync
test /tmp/luminux-bin/anicraft -ef /tmp/artcraft_launch.py
test ! -s "$state/versions"
echo "Verified publisher update to AniCraft $expected, hold and disabled source"
