#!/bin/sh
set -eu
apk add --no-cache build-base wayland-dev wayland-libs-client libxkbcommon-dev
mkdir /work
cd /work
tar xzf /out/sources/protocols.tar.gz --strip-components=2 wayvnc-0.10.0/protocols
: > /out/guest/Wayland-protocols.txt
for protocol in wlr-screencopy-unstable-v1 wlr-virtual-pointer-unstable-v1 virtual-keyboard-unstable-v1; do
  sed -n '/<copyright>/,/<\/copyright>/p' "$protocol.xml" >> /out/guest/Wayland-protocols.txt
  wayland-scanner client-header "$protocol.xml" "$protocol.h"
  wayland-scanner private-code "$protocol.xml" "$protocol.c"
done
cc -O2 -Wall -Werror -I. /out/sources/wayland.c ./*.c -lwayland-client -lxkbcommon -o /out/guest/luminux-wl
cd /out/guest
strip luminux-wl
# wlroots links the system libdrm separately from the ICD. Build a private
# compositor copy with the same narrow render-node rules as ci/mesa.sh.
apk add --no-cache curl meson samurai linux-headers xz
cd /work
curl -fsSL --retry 3 https://dri.freedesktop.org/libdrm/libdrm-2.4.133.tar.xz -o /out/sources/libdrm-2.4.133.tar.xz
echo 'fc68f9d0ba2ea63c9432a299e14fea09fad7a8a66e8039fcd7802ca59f77b4f5  /out/sources/libdrm-2.4.133.tar.xz' | sha256sum -c -
tar xJf /out/sources/libdrm-2.4.133.tar.xz
cd libdrm-2.4.133
python3 - <<'PY'
from pathlib import Path
file = Path("xf86drm.c")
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
# A headless allocator reopens its render fd by name. Only resolve a
# real, matching character device in the session's private /dev.
for fn in ("drmGetRenderDeviceNameFromFd", "drmGetDeviceNameFromFd2"):
    anchor = fn + "(int fd)\n{\n"
    assert text.count(anchor) == 1, fn
    text = text.replace(anchor, anchor + """
    struct stat supplied, candidate;
    if (!fstat(fd, &supplied) && S_ISCHR(supplied.st_mode) &&
        major(supplied.st_rdev) == DRM_MAJOR &&
        (minor(supplied.st_rdev) == 128 || minor(supplied.st_rdev) == 129)) {
        const char *path = minor(supplied.st_rdev) == 128 ?
            "/dev/dri/renderD128" : "/dev/dri/renderD129";
        if (!lstat(path, &candidate) && S_ISCHR(candidate.st_mode) &&
            candidate.st_rdev == supplied.st_rdev)
            return strdup(path);
    }
""")
file.write_text(text)
PY
meson setup build -Dbuildtype=release -Dauto_features=disabled -Ddefault_library=shared
ninja -C build -j3
cp -L build/libdrm.so.2 /out/guest/libdrm.so.2
# Preserve the upstream copyright notices and license terms with the library.
sed -n '1,/^#include/p' xf86drm.c > /out/guest/Compositor-DRM.txt
for src in xf86drmMode.c xf86drmHash.c xf86drmRandom.c xf86drmSL.c; do
    if test -f "$src"; then sed -n '1,/^#include/p' "$src" >> /out/guest/Compositor-DRM.txt; fi
done
cd /out/guest
strip libdrm.so.2
readelf -d libdrm.so.2 | grep 'SONAME.*libdrm.so.2'
sha256sum Xvnc luminux-wl libdrm.so.2 > Xvnc.sha256
