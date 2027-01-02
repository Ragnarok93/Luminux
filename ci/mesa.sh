#!/bin/sh
# Build X11 and native Wayland Vulkan ICDs against the same musl ABI as the Alpine desktop.
set -eu
apk add --no-cache build-base linux-headers meson samurai ccache bison flex python3 py3-mako py3-packaging \
  py3-yaml py3-ply py3-cparser libdrm-dev wayland-dev wayland-protocols libx11-dev libxcb-dev libxrandr-dev libxfixes-dev \
  libxshmfence-dev libxxf86vm-dev xorgproto glslang-dev expat-dev zlib-dev xz patch elfutils-dev
apk info -v | sort > /out/sources/packages.txt
export CCACHE_DIR=/cc CCACHE_MAXSIZE=500M
mkdir /mesa
cd /mesa
if [ "$GPU" = xclipse ]; then
  tar xzf /out/sources/xclipse.tar.gz --strip-components=1
  mkdir -p subprojects/packagecache
  cp /out/sources/libdrm*.tar.xz subprojects/packagecache/
  set -- -Dvulkan-drivers=amd -Dallow-fallback-for=libdrm --force-fallback-for=libdrm -Dlibdrm:default_library=static
  target=src/amd/vulkan/libvulkan_radeon.so
  cp android/NOTICE.txt /out/guest/xclipse-NOTICE.txt
else
  tar xJf /out/sources/mesa.tar.xz --strip-components=1
  set -- -Dvulkan-drivers=freedreno -Dfreedreno-kmds=kgsl
  target=src/freedreno/vulkan/libvulkan_freedreno.so
  cp docs/license.rst /out/guest/adreno-NOTICE.txt
fi
meson setup out --prefix=/usr --buildtype=release -Doptimization=1 -Db_ndebug=true \
  -Dplatforms=x11,wayland -Dgallium-drivers= -Dvulkan-layers= -Dtools= \
  -Dllvm=disabled -Dzstd=disabled -Dlmsensors=disabled -Dperfetto=false -Dvalgrind=disabled \
  -Dlibunwind=disabled -Dxmlconfig=enabled -Dglx=disabled -Dgbm=disabled -Degl=disabled \
  -Dopengl=false -Dgles1=disabled -Dgles2=disabled "$@"
if [ "$GPU" = xclipse ]; then
  # This static libdrm is private to RADV. The guest has no host sysfs. Recognize
  # only the two supported Linux DRM render minors. Mesa still probes amdgpu via
  # drmGetVersion and validates the GPU. Do not create or chmod any device node.
  python3 - <<'PY'
from pathlib import Path
file = Path("subprojects/libdrm-2.4.133/xf86drm.c")
text = file.read_text()
def prepend(signature, body):
    global text
    anchor = "static " + signature + "\n{\n"
    assert text.count(anchor) == 1, signature
    text = text.replace(anchor, anchor + body)
prepend("bool drmNodeIsDRM(int maj, int min)", """
    if (maj == DRM_MAJOR && (min == 128 || min == 129))
        return true;
""")
prepend("int drmParseSubsystemType(int maj, int min)", """
    if (maj == DRM_MAJOR && (min == 128 || min == 129))
        return DRM_BUS_PLATFORM;
""")
anchor = "    ret = drmParseOFBusInfo(maj, min, dev->businfo.platform->fullname);"
assert text.count(anchor) == 1
text = text.replace(anchor, """
    if (maj == DRM_MAJOR && (min == 128 || min == 129) && node_type == DRM_NODE_RENDER) {
        snprintf(dev->businfo.platform->fullname, DRM_PLATFORM_DEVICE_NAME_LEN, "%s", node);
        dev->deviceinfo.platform = (drmPlatformDeviceInfoPtr)(ptr + sizeof(drmPlatformBusInfo));
        *device = dev;
        return 0;
    }
""" + anchor)
file.write_text(text)
# A CPU-visible Wayland/XCB copy must never read before a successful GPU
# wait. Preserve the per-swapchain error for the final VkResult too.
wsi = Path("src/vulkan/wsi/wsi_common.c")
text = wsi.read_text()
old = """      if (swapchain->sw) {
         wsi->WaitForFences(vk_device_to_handle(dev),
                            1, &swapchain->fences[image_index], true, ~0ull);
      }"""
assert text.count(old) == 1
wsi.write_text(text.replace(old, """      if (swapchain->sw) {
         results[i] = wsi->WaitForFences(vk_device_to_handle(dev), 1,
                                         &swapchain->fences[image_index], true, ~0ull);
         if (results[i] != VK_SUCCESS)
            continue;
      }"""))
PY
fi
ninja -C out -j4 -k5 "$target"
lib="/out/guest/$GPU.so"
strip -o "$lib" "out/$target"
readelf -d "$lib" | grep NEEDED
readelf -Ws "$lib" | grep vk_icdGetInstanceProcAddr
# Require both WSI paths in the final stripped ARM64 driver.
for extension in VK_KHR_wayland_surface VK_KHR_xcb_surface; do
  grep -aFq "$extension" "$lib"
done
readelf -d "$lib" | grep -F 'libwayland-client.so'
python3 -c 'import ctypes,sys; ctypes.CDLL(sys.argv[1]).vk_icdGetInstanceProcAddr' "$lib"
cd /out/guest
sha256sum "$GPU.so" > "$GPU.sha256"
