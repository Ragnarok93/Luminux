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
packages=(cutefish-desktop cutefish-compositor cutefish-core cutefish-toolkit
          cutefish-framework cutefish-filemanager cutefish-terminal cutefish-text-editor
          cutefish-calculator cutefish-icon-theme cutefish-wallpapers)
apt-get download "${packages[@]}"
{
    echo '## Cutefish nightly packages for Debian 13'
    echo
    echo "Verified archive key \`$fingerprint\` and signed trixie-nightly index."
    echo
    echo '| Package | Version | Architecture |'
    echo '| --- | --- | --- |'
    for package in "${packages[@]}"; do
        files=("${package}"_*.deb)
        [[ ${#files[@]} == 1 ]]
        deb=${files[0]}
        [[ $(dpkg-deb --field "$deb" Package) == "$package" ]]
        dpkg-deb -f "$deb" Package Depends >&2
        dpkg-deb -c "$deb" | awk '/usr\/(bin|lib)\// && (/\.so/ || /\/bin\//) {print $6}' >&2
        arch=$(dpkg-deb --field "$deb" Architecture)
        version=$(dpkg-deb --field "$deb" Version)
        expected=arm64
        case "$package" in cutefish-desktop|cutefish-icon-theme|cutefish-wallpapers) expected=all ;; esac
        [[ "$arch" == "$expected" && "$version" =~ ^[0-9A-Za-z.+:~-]+$ ]]
        printf '| %s | %s | %s |\n' "$package" "$version" "$arch"
    done
    echo
    echo 'This job checks archive data only. The ARM64 desktop matrix tests the labwc preview separately.'
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
sha256sum -- ./*.deb

for f in cutefish-icon-theme*.deb cutefish-terminal*.deb cutefish-calculator*.deb cutefish-wallpapers*.deb cutefish-filemanager*.deb; do
  dpkg-deb -c "$f" | awk '/(default|index.theme|cutefish-terminal|cutefish-filemanager|cutefish-calculator|backgrounds|org.cutefish)/ {print $6,$7,$8}' | sed -n '1,24p'
  dpkg-deb -x "$f" files
done
grep -hE '^(Name|Icon|Exec)=' files/usr/share/applications/*.desktop
ls files/usr/share/icons
