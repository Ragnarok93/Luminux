#!/usr/bin/env bash
set -euo pipefail
mkdir -p app/build/fixtures
filter=${1:-}
download() {
  [[ $1 == "$filter"* ]] || return 0
  local file=app/build/fixtures/$1
  curl -fsSL --retry 3 --max-time 150 "$2" -o "$file"
  echo "$1  $file" | sha256sum -c -
}
download 4b14c18f7e90a063b61462ea1462a5732c154bf6adad594974fe6487cd98a8de https://raw.githubusercontent.com/alpinelinux/docker-alpine/0c9af76133a2dd9a31dedf3600e423087b29a879/aarch64/alpine-minirootfs-3.24.4-aarch64.tar.gz
download 9ecb652be573c707bd41b8b97f2597c2edd52a5ca421b966f5c8fc8a118ba6ed https://raw.githubusercontent.com/debuerreotype/docker-debian-artifacts/c6456e3451089a15330de6fa33c75d47fa1ef247/trixie/slim/oci/blobs/rootfs.tar.gz
download a91d5a93010193712d346d761372b7c9db6dfcf093893161c64ca107f05914f2 https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/ubuntu-base-24.04.5-base-arm64.tar.gz
