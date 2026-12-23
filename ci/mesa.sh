#!/bin/sh
# Build X11 Vulkan ICDs against the same musl ABI as the Alpine desktop.
set -eu
apk add --no-cache build-base linux-headers meson samurai ccache bison flex python3 py3-mako py3-packaging \
  py3-yaml py3-ply py3-cparser libdrm-dev libx11-dev libxcb-dev libxrandr-dev libxfixes-dev \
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
  -Dplatforms=x11 -Dgallium-drivers= -Dvulkan-layers= -Dtools= \
  -Dllvm=disabled -Dzstd=disabled -Dlmsensors=disabled -Dperfetto=false -Dvalgrind=disabled \
  -Dlibunwind=disabled -Dxmlconfig=enabled -Dglx=disabled -Dgbm=disabled -Degl=disabled \
  -Dopengl=false -Dgles1=disabled -Dgles2=disabled "$@"
ninja -C out -j4 -k5 "$target"
lib="/out/guest/$GPU.so"
strip -o "$lib" "out/$target"
readelf -d "$lib" | grep NEEDED
readelf -Ws "$lib" | grep vk_icdGetInstanceProcAddr
python3 -c 'import ctypes,sys; ctypes.CDLL(sys.argv[1]).vk_icdGetInstanceProcAddr' "$lib"
cd /out/guest
sha256sum "$GPU.so" > "$GPU.sha256"
