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
        mv metadata "$pkg.metadata"
    done
    python3 -I - <<'PY'
from pathlib import Path
import runpy
worker = runpy.run_path("/tmp/artcraft.py")
choose = worker["install_release"]
for key, pin in worker["RELEASES"].items():
    text = Path(key + ".metadata").read_text()
    candidate = choose(key, text)
    assert choose(key, "") == pin
    assert candidate.name == pin.name and candidate.version + "-1" in text
    worker["RELEASES"][key] = pin._replace(version="0.0.0", sha256="0"*64)
    assert choose(key, text) == candidate
    newer = pin._replace(version="999999.0.0")
    worker["RELEASES"][key] = newer
    assert choose(key, text) == newer
    worker["RELEASES"][key] = candidate
    for bad in (text + text, text.replace("Architecture: arm64", "Architecture: amd64"),
                text.replace("pool/main/", "pool/other/"), text.replace(candidate.sha256, "0"*64),
                text.replace("Package: " + key, "Package: other"), text.replace("Size: ", "Size: -")):
        try:
            choose(key, bad)
        except ValueError:
            continue
        raise AssertionError("accepted incompatible metadata for " + key)
PY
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
artcraft_user_source
artcraft_sync check
test ! -e "$state/versions"
rm /etc/apt/sources.list.d/disabled-artcraft.list
apt-mark hold anicraft
if artcraft_install anicraft; then exit 1; else test "$?" = 100; fi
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

# Simulate an older APK's catalog in the disposable worker only. A stale
# install request must leave the newer package intact. After removal, a real
# Store transaction must resolve the signed upstream release and verify it.
cp /tmp/artcraft.py /tmp/artcraft.py.orig
trap 'mv -f /tmp/artcraft.py.orig /tmp/artcraft.py' EXIT
sed -i '/^if __name__ ==/i RELEASES["anicraft"] = RELEASES["anicraft"]._replace(version="0.0.0", sha256="0"*64)' /tmp/artcraft.py
if artcraft_install anicraft; then exit 1; else test "$?" = 100; fi
test "$(dpkg-query -W -f='${Version}' anicraft)" = "$expected"
apt-get -y purge anicraft
mkdir -p /var/lib/luminux-debs
touch /var/lib/luminux-debs/anicraft
if artcraft_install anicraft; then exit 1; else test "$?" = 100; fi
rm /var/lib/luminux-debs/anicraft
live_store install-artcraft-anicraft | tee /tmp/artcraft-fresh.log
for marker in LUMINUX_STORE_ARTCRAFT_100 LUMINUX_STORE_REFRESH LUMINUX_STORE_INSTALL; do
    grep -Fx "$marker" /tmp/artcraft-fresh.log
done
if grep -E '^Get:[0-9]+ https?://[^[:space:]]+ .* anicraft arm64 ' /tmp/artcraft-fresh.log; then
    echo "APT downloaded AniCraft again after the verified release download" >&2
    exit 1
fi
test "$(dpkg-query -W -f='${Version}' anicraft)" = "$expected"
grep -F 'Verified AniCraft ' /tmp/artcraft-fresh.log
echo "Verified fresh signed AniCraft install from a stale APK catalog"
