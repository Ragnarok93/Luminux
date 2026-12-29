#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
top="$PWD"
out="$top/app/src/main/jniLibs/arm64-v8a"
licenses="$top/app/src/main/assets/licenses/homefs"
sources="$top/build/sources"
mkdir -p "$out" "$licenses" "$sources"
cp ci/home.sh "$sources/"
cp -r tools/homefs "$sources/"
cd "$sources/homefs"
go mod verify
go mod vendor
for mod in github.com/hanwen/go-fuse/v2 go.etcd.io/bbolt golang.org/x/sys; do
    cp "vendor/$mod/LICENSE" "$licenses/${mod//\//-}.txt"
done
cp "$(go env GOROOT)/LICENSE" "$licenses/Go.txt"
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -buildvcs=false -trimpath -mod=vendor \
    -ldflags="-s -w -R 65536" -o "$out/libluminux-homefs.so" .
readelf -h "$out/libluminux-homefs.so" | grep AArch64
if readelf -lW "$out/libluminux-homefs.so" | grep -E 'INTERP|RWE'; then exit 1; fi
