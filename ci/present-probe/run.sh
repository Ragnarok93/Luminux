#!/usr/bin/env bash
# Run from the repo root on a Linux Actions host with a JDK, g++ and libvulkan-dev.
set -euo pipefail
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/android" "$work/waylandcomp/src"
jdk="${JAVA_HOME:-$(dirname "$(dirname "$(readlink -f "$(command -v javac)")")")}"
# The driver dispatch members use the standard Vulkan prototypes. No GPU or ICD is loaded.
{
    echo 'struct vk_api {'
    grep -oE 'vk\.[A-Z][A-Za-z0-9_]+' ci/graphics/display.cpp | cut -d. -f2 | LC_ALL=C sort -u |
        awk '{ print "    PFN_vk" $1 " " $1 ";" }'
    echo '};'
    echo 'static vk_api g_vk{};'
    echo 'static int vk_loader_open(const char*, const char*, const char*) { return 0; }'
    echo 'static void vk_loader_load_instance(VkInstance) {}'
    echo 'static void vk_loader_load_device(VkDevice) {}'
    echo 'static PFN_vkGetInstanceProcAddr vk_loader_gipa() { return [](VkInstance,const char*) -> PFN_vkVoidFunction { return nullptr; }; }'
} > "$work/waylandcomp/src/vk_loader.h"
# The Android API stubs are declared in probe.cpp.
touch "$work/android/"{hardware_buffer_jni,native_window_jni}.h
g++ -std=c++17 -Wall -Werror -O1 -I"$work" -I"$jdk/include" -I"$jdk/include/linux" -Ici/graphics \
    "$(dirname "$0")/probe.cpp" -o "$work/probe"
"$work/probe"
