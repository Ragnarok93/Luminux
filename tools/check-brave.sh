#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# GitHub-hosted ARM64 fixture only. Use the same disposable Debian root and
# browser dependencies as Chromium. Never execute vendor maintainer scripts,
# install a repository, create a setuid helper, or package Brave with the APK.
set -euo pipefail
root=${1:-/tmp/guest}
[[ ${GITHUB_ACTIONS:-} == true && "$root" == /tmp/guest && "$EUID" != 0 ]]
[[ -d "$root/opt" && ! -L "$root/opt" && ! -e "$root/opt/brave.com" && ! -L "$root/opt/brave.com" ]]
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
version=1.101.68
deb="brave-browser_${version}_arm64.deb"
# GitHub asset digest from github.com/brave/brave-browser/releases/tag/v1.101.68
pin=6ee8ecf95bfbe9f7a781275bb17a7a5c781d9f07268bac320a1aa6f6a640d851
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-time 180 --max-filesize 160000000 \
  "https://github.com/brave/brave-browser/releases/download/v$version/$deb" -o "$work/$deb"
printf '%s  %s\n' "$pin" "$work/$deb" | sha256sum --check -
[[ $(dpkg-deb -f "$work/$deb" Package) == brave-browser ]]
[[ $(dpkg-deb -f "$work/$deb" Version) == "$version" ]]
[[ $(dpkg-deb -f "$work/$deb" Architecture) == arm64 ]]
dpkg-deb -x "$work/$deb" "$work/payload"
source="$work/payload/opt/brave.com"
[[ -x "$source/brave/brave" && ! -L "$source/brave/brave" ]]
readelf -h "$source/brave/brave" | grep -E 'Machine: +AArch64$'
find "$source" -type f -exec chmod a-s {} +
cp -a "$source" "$root/opt/"
echo "Verified Brave stable $version (ARM64) for disposable desktop smoke tests"
