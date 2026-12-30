#!/usr/bin/env bash
# Android ARM64 build based on Droid-Deck/DroidDeck tools/proot/build.sh (GPL-3.0).
set -euo pipefail
out="$PWD/app/src/main/jniLibs/arm64-v8a"
notices="$PWD/app/src/main/assets/licenses"
here="$PWD/tools"
ndk="${ANDROID_NDK_LATEST_HOME:-$ANDROID_NDK_HOME}"
bin="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
cc="$bin/aarch64-linux-android26-clang"
mkdir -p "$out" "$notices" build/sources
sources="$PWD/build/sources"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
fetch() {
  local project=$1 digest=$2
  shift 2
  for url in "$@"; do
    curl --retry 3 -fsSL --max-time 100 "$url" -o "$sources/$project.tar.gz" && break
  done
  echo "$digest  $sources/$project.tar.gz" | sha256sum -c -
  mkdir "$project"
  tar xzf "$sources/$project.tar.gz" -C "$project" --strip-components=1
}
source "$here/proot-sources.sh"
fetch_proot proot
fetch_proot proot-darwin
cmp proot/COPYING proot-darwin/COPYING
fetch talloc dc46c40b9f46bb34dd97fe41f548b0e8b247b77a918576733c528e83abd854dd \
  https://www.samba.org/ftp/talloc/talloc-2.4.3.tar.gz https://distfiles.macports.org/talloc/talloc-2.4.3.tar.gz
cp proot/COPYING "$notices/PRoot.txt"
cp talloc/LICENSE "$notices/talloc.txt"
mkdir config bin
cp "$here/talloc-config.h" config/config.h
"$cc" -O2 -fPIC -c -D__STDC_WANT_LIB_EXT1__=1 -DHAVE_CONFIG_H -Iconfig -Italloc -Italloc/lib/replace talloc/talloc.c -o talloc.o
"$bin/llvm-ar" rcs libtalloc.a talloc.o
ln -s "$bin/llvm-readelf" bin/readelf
ln -s "$(command -v gawk)" bin/awk
for project in proot proot-darwin; do
  PATH="$work/bin:$PATH" make -C "$project"/src -j2 CC="$cc" STRIP="$bin/llvm-strip" \
    OBJCOPY="$bin/llvm-objcopy" OBJDUMP="$bin/llvm-objdump" \
    CPPFLAGS="-D_FILE_OFFSET_BITS=64 -D_GNU_SOURCE -I. -I$work/talloc -DARG_MAX=131072 -Wno-error=implicit-function-declaration" \
    LDFLAGS="$work/libtalloc.a -Wl,-z,noexecstack,-z,max-page-size=16384" \
    PROOT_UNBUNDLE_LOADER=/nonexistent proot loader
  install -m755 "$project"/src/proot "$out/lib${project}.so"
  install -m755 "$project"/src/loader/loader "$out/lib${project}-loader.so"
done
"$bin/llvm-strip" --strip-unneeded "$out"/*.so
for f in "$out"/*.so; do
  "$bin/llvm-readelf" -h "$f" | grep AArch64
  "$bin/llvm-readelf" -d "$f" | grep NEEDED || true
done
cp "$here"/{talloc-config.h,native.sh,proot-sources.sh} "$sources/"
"$cc" -O2 -fPIE -pie -Wl,-z,max-page-size=16384,-z,noexecstack "$here/chroot.c" -o "$out/libluminux-chroot.so"
cp "$here/chroot.c" "$here/desktop.h" "$here/home-mount.h" "$sources/"
(cd "$here/.." && bash ci/home.sh)
"$cc" -O2 -Wall -Werror -fPIC -shared -Wl,-z,max-page-size=16384,-z,noexecstack "$here/bulk.c" -o "$out/libluminux-bulk.so"
cp "$here/bulk.c" "$sources/"
