#!/usr/bin/env bash
# musl reads PT_GNU_STACK only at process startup. Give guest threads room for
# LLVM shader compilation without modifying Alpine packages or overriding symbols.
set -euo pipefail
dir=$1
if [[ -n "${ANDROID_NDK_LATEST_HOME:-}" ]]; then
  PATH="$ANDROID_NDK_LATEST_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin:$PATH"
fi
printf '%s\n' 'static const int marker __attribute__((used)) = 1;' |
  clang --target=aarch64-linux-musl -fuse-ld=lld -fPIC -shared -nostdlib \
    -Wl,-z,stack-size=2097152,-z,noexecstack,-z,max-page-size=16384 \
    -x c - -o "$dir/luminux-stack.so"
readelf -lW "$dir/luminux-stack.so" | grep GNU_STACK | grep -E '0x0*200000 +RW '
if readelf -SW "$dir/luminux-stack.so" | grep -E '\.(init_array|fini_array|init |fini )'; then exit 1; fi
