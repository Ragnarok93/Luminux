#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Official archive and primary key fingerprint published at https://download.cutefish.org/
# Check the data in a disposable APT state. Never install packages or run their scripts.
set -Eeuo pipefail
trap 'echo "Cutefish verification failed at line $LINENO" >&2' ERR
export LC_ALL=C
url=https://download.cutefish.org/debian
fingerprint=5F527F0CB9764BA0AF99BAE5F4A430BC9E1091A7
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
export GNUPGHOME="$work/gnupg" APT_CONFIG="$work/apt.conf"
mkdir -m 700 gnupg
curl --proto '=https' -fsSL --retry 3 --max-time 45 --max-filesize 1048576 \
    "$url/cutefish.asc" -o cutefish.asc
primary=$(gpg --batch --no-options --with-colons --show-keys cutefish.asc |
    awk -F: '$1=="pub" { next_primary=1 } $1=="fpr" && next_primary { print $10; next_primary=0 }')
if [[ "$primary" != "$fingerprint" ]]; then
    echo "Unexpected Cutefish archive key. Verify the signing key with upstream." >&2
    exit 1
fi

# Do not read runner sources, keys, package lists, caches, credentials or APT hooks.
mkdir -p etc/{apt.conf.d,sources.list.d,trusted.gpg.d,preferences.d,auth.conf.d} \
    state/lists/partial cache/archives/partial
touch state/status
cat > "$APT_CONFIG" <<EOF
Dir::Etc "$work/etc";
Dir::State "$work/state";
Dir::State::status "$work/state/status";
Dir::Cache "$work/cache";
APT::Architecture "arm64";
Acquire::Languages "none";
Acquire::Retries "3";
Acquire::https::Timeout "45";
EOF
echo "deb [arch=arm64 signed-by=$work/cutefish.asc,$fingerprint] $url trixie-nightly main" > etc/sources.list
apt-get -o APT::Update::Error-Mode=any update
shopt -s nullglob
release=(state/lists/*_InRelease)
[[ ${#release[@]} == 1 ]]
grep -Fx 'Origin: Cutefish' "${release[0]}"
grep -Fx 'Codename: trixie-nightly' "${release[0]}"
grep -Fx 'Suite: trixie-nightly' "${release[0]}"
grep -E '^Architectures: .*\barm64\b' "${release[0]}"
grep '^Date: ' "${release[0]}"

# APT verifies the archive hashes against the signed index. Read only control
# fields from the resulting files and publish neither package payloads nor keys.
apt-cache pkgnames | sort | tee all
apt-cache show $(grep '^cutefish-' all) | grep -E '^(Package|Depends|Description|Size|Recommends|Suggests):'
for p in $(grep '^cutefish-' all | grep -vE '(-dbgsym|-dev|-dbg|-wallpapers|-icon-theme|-backgrounds|-firmware|-fonts)$'); do
  size=$(apt-cache show "$p" |awk '/^Size:/ {print $2; exit}')
  if [ "$size" -lt 40000000 ]; then
    apt-get download "$p"
    echo "CONTENTS $p"
    dpkg-deb -c "$p"_*.deb |awk '/usr\/(bin\/|share\/(applications|dbus-1\/services|metainfo)\/|libexec\/)/{print $6}' |head -80 || true
    mkdir -p "$p"
    dpkg-deb -x "$p"_*.deb "$p"
    for x in "$p"/usr/share/applications/*.desktop; do [ -f "$x" ] && { echo "$x"; grep -E '^(Exec|Name|Icon|NoDisplay|TryExec|Hidden|OnlyShowIn)=' "$x"; }; done
  fi
done
