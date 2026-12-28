#!/usr/bin/env bash
# Pull only the Android loader sources. No upstream APK, prebuilt drivers or assets.
set -euo pipefail
rev=cc7a51d9788b640994cb42225d4af02f3749cba1
root="$PWD"
out="$root/app/src/main/jniLibs/arm64-v8a"
notices="$root/app/src/main/assets/licenses"
src="$root/build/sources/graphics"
mkdir -p "$src" "$out" "$notices"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git -C "$work" init -q
git -C "$work" remote add origin https://github.com/Droid-Deck/DroidDeck.git
git -C "$work" config remote.origin.promisor true
git -C "$work" config remote.origin.partialclonefilter blob:none
# The original remote can be unavailable. Fetch only the identical pinned
# revision from a public fork, including for the partial clone's lazy blobs.
if ! git -C "$work" fetch --no-tags --depth=1 --filter=blob:none origin "$rev"; then
  git -C "$work" remote set-url origin https://github.com/The412Banner/DroidDeck.git
  git -C "$work" fetch --no-tags --depth=1 --filter=blob:none origin "$rev"
fi
test "$(git -C "$work" rev-parse FETCH_HEAD)" = "$rev"
cpp=app/src/main/cpp
git -C "$work" checkout -q FETCH_HEAD -- LICENSE "$cpp/adrenotools" "$cpp/waylandcomp/src/vk_loader."{c,h}
cp -r "$work/$cpp/adrenotools" "$src/"
mkdir -p "$src/waylandcomp/src"
cp "$work/$cpp/waylandcomp/src/vk_loader."{c,h} "$src/waylandcomp/src/"
cp "$work/LICENSE" "$notices/DroidDeck.txt"
cp "$src/adrenotools/LICENSE" "$notices/AdrenoTools.txt"
cp "$src/adrenotools/lib/linkernsbypass/LICENSE" "$notices/Loader.txt"
cp ci/graphics.sh ci/graphics/* "$src/"
cp THIRD_PARTY.md "$notices/Components.md"
# Keep pristine upstream files and the transformation in the source artifact.
cp -r "$src" "$work/native"
cd "$work/native"
python3 adapt.py
ndk="${ANDROID_NDK_LATEST_HOME:-$ANDROID_NDK_HOME}"
cmake -S . -B out -G Ninja -DCMAKE_TOOLCHAIN_FILE="$ndk/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-26 -DANDROID_STL=c++_static \
  -DANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES=ON -DCMAKE_BUILD_TYPE=Release
cmake --build out --target luminux-display luminux-wayland main_hook
for lib in libluminux-display.so libluminux-wayland.so libmain_hook.so libhook_impl.so; do
  install -m755 "$(find out -name "$lib" -print -quit)" "$out/$lib"
  "$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip" --strip-unneeded "$out/$lib"
done
