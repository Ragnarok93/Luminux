#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build one private overlay in a disposable secret-free ARM64 job, never on
# the phone. Inputs: clean pinned editor/ and compositor/protocols/ checkouts.
set -euo pipefail
if (( $# < 1 || $# > 2 )); then
    echo "usage: bash ci/artcraft-private.sh EDITOR [NEW_OVERLAY]" >&2
    exit 64
fi
key=$1
output=${2:-overlay}
[[ ! -e "$output" && ! -L "$output" && ! -e editor/target ]]
[[ $(uname -sm) == "Linux aarch64" && $(id -u) != 0 ]] || {
    echo "Run this build on an unprivileged ARM64 Linux worker" >&2
    exit 1
}
toolchain=1.100.0
[[ $(rustc "+$toolchain" --version) == "rustc $toolchain "* ]]
python3 -I ci/artcraft-source.py "$key" editor
[[ -z $(git -C editor clean -ndx) ]]
checkout_resource() {
    local repo=$1 rev=$2
    [[ "$rev" =~ ^[0-9a-f]{40}$ ]]
    if [[ ! -e "$repo" ]]; then
        git init --quiet "$repo"
        git -C "$repo" fetch --quiet --no-tags --depth=1 "https://github.com/storytold/$repo.git" "$rev"
        git -C "$repo" checkout --quiet --detach FETCH_HEAD
    fi
    [[ $(git -C "$repo" rev-parse HEAD) == "$rev" ]]
    [[ -z $(git -C "$repo" status --porcelain --ignored) ]]
}

# As in the publisher's checkout-craft-i18n action, opt in only when the
# release pins its interface catalogs. Never build against a moving branch.
unset CRAFT_I18N_DIR CRAFT_I18N_REQUIRED
if [[ -f editor/craft-i18n.rev ]]; then
    checkout_resource craft-i18n "$(<editor/craft-i18n.rev)"
    export CRAFT_I18N_DIR="$PWD/craft-i18n" CRAFT_I18N_REQUIRED=1
fi
unset CRAFT_FONTS_DIR CRAFT_FONTS_REQUIRED VECTORCRAFT_PACKAGED
fonts=$(jq -r --arg key "$key" '.[$key].fonts // empty' ci/artcraft-pins.json)
if [[ -n "$fonts" ]]; then
    checkout_resource craft-fonts "$fonts"
    python3 -I ci/artcraft-source.py "$key" editor --fonts craft-fonts
    export CRAFT_FONTS_DIR="$PWD/craft-fonts" CRAFT_FONTS_REQUIRED=1
    if [[ "$key" == vectorcraft ]]; then export VECTORCRAFT_PACKAGED=1; fi
fi
python3 -I ci/artcraft-source.py "$key" editor --protocol compositor/protocols/cutefish-main-menu-v1.xml
python3 -I ci/artcraft-notices.py prepare "$key" editor

# Match the optional features in each upstream packaging/linux/package.sh.
features=()
case "$key" in
    photocraft|lightcraft) features=(--features heif) ;;
    filmcraft) features=(--features neural-voices) ;;
esac
export RUSTFLAGS='-C link-arg=-fuse-ld=lld'
if [[ "$key" == lightcraft || "$key" == effectcraft ]]; then
    # gemm-f16 0.19 emits FP16 arithmetic instructions unconditionally.
    grep -qw asimdhp /proc/cpuinfo && grep -qw fphp /proc/cpuinfo || {
        echo "The selected editor requires ARM FP16 SIMD and scalar instructions" >&2
        exit 1
    }
    export RUSTFLAGS="$RUSTFLAGS -C target-feature=+fp16"
fi
# Use a release build with bounded peak linker memory on the hosted worker.
export CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=3 CARGO_PROFILE_RELEASE_STRIP=symbols
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS=32 CARGO_PROFILE_RELEASE_LTO=off
export CARGO_PROFILE_RELEASE_OPT_LEVEL=1 CARGO_PROFILE_RELEASE_DEBUG=0
export CARGO_TARGET_DIR="$PWD/editor/target"
export CARGO_NET_RETRY=5 CARGO_NET_GIT_FETCH_WITH_CLI=true
(
    cd editor
    cargo "+$toolchain" test --release --locked -p luminux-artcraft-wayland
    cargo "+$toolchain" build --release --locked --bin "$key" -p "$key" "${features[@]}" \
        --message-format=json-render-diagnostics > target/luminux-build.jsonl
)
binary="editor/target/release/$key"
file "$binary"
readelf -l "$binary" | grep -F '/lib/ld-linux-aarch64.so.1'
python3 -I ci/artcraft-bundle.py "$key" editor "$binary" "$output"
