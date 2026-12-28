#!/bin/sh
set -eu
compare=
case "${1:-alpine}" in
  alpine)
    apk add --no-cache build-base wayland-dev wayland-libs-client libxkbcommon-dev \
      wayland-protocols mesa-dev linux-headers
    apk info -v | sort > /out/sources/wayland-packages.txt ;;
  debian)
    compare=-DLUMINUX_COMPARE_WLR_SHM
    export DEBIAN_FRONTEND=noninteractive
    apt-get -o Acquire::Retries=3 -q update
    apt-get -o Acquire::Retries=3 -qy install --no-install-recommends \
      build-essential libwayland-dev libwayland-bin libxkbcommon-dev libgbm-dev wayland-protocols
    dpkg-query -W > /out/sources/wayland-packages.txt ;;
  *) exit 64 ;;
esac
mkdir /work
cd /work
tar xzf /out/sources/protocols.tar.gz --strip-components=2 wayvnc-0.10.0/protocols
: > /out/guest/Wayland-protocols.txt
for protocol in ext-image-capture-source ext-image-copy-capture ext-foreign-toplevel-list; do
  cp "/usr/share/wayland-protocols/staging/$protocol/$protocol-v1.xml" .
done
cp /usr/share/wayland-protocols/stable/linux-dmabuf/linux-dmabuf-v1.xml .
cp ext-*.xml linux-dmabuf-v1.xml /out/sources/
for protocol in wlr-screencopy-unstable-v1 wlr-virtual-pointer-unstable-v1 virtual-keyboard-unstable-v1 \
  ext-image-capture-source-v1 ext-image-copy-capture-v1 ext-foreign-toplevel-list-v1 linux-dmabuf-v1; do
  sed -n '/<copyright>/,/<\/copyright>/p' "$protocol.xml" >> /out/guest/Wayland-protocols.txt
  wayland-scanner client-header "$protocol.xml" "$protocol.h"
  wayland-scanner private-code "$protocol.xml" "$protocol.c"
done
cc -O2 -Wall -Werror $compare -I. -Wl,-z,max-page-size=16384,-z,relro,-z,now \
  /out/sources/wayland.c ./*.c -lwayland-client -lxkbcommon -lgbm -o /out/guest/luminux-wl
# Exercise the DMA-BUF -> sealed slot copy on ARM64 even without a GPU.
# Use padded source strides and alternate slots with disjoint dirty areas.
cat > /tmp/check-copy.c <<'C'
#define main bridge_main
#include "/out/sources/wayland.c"
#undef main
// Deterministic interruptions without depending on runner scheduling.
static uint64_t clock_us;
static int interrupts,flush_error,poll_error;
static short wake;
int __wrap_clock_gettime(clockid_t id,struct timespec *t) {
    CHECK(id==CLOCK_MONOTONIC);
    t->tv_sec=clock_us/1000000;
    t->tv_nsec=(clock_us%1000000)*1000;
    return 0;
}
int __wrap_wl_display_flush(struct wl_display *d) {
    errno=flush_error;
    return flush_error ? -1 : 0;
}
int __wrap_poll(struct pollfd *fds,nfds_t count,int timeout) {
    if (count==1) {
        CHECK(clock_us<250000);
        CHECK(timeout==(int)((250000-clock_us+999)/1000));
    } else {
        CHECK(count==2 && timeout==-1);
        CHECK(fds[0].events==(POLLIN|(flush_error==EAGAIN ? POLLOUT : 0)));
    }
    if (interrupts>0) {
        interrupts--;
        clock_us+=90050;
        errno=EINTR;
        return -1;
    }
    if (poll_error) { errno=poll_error; return -1; }
    fds[0].revents=wake;
    return wake!=0;
}
static void check_waits(void) {
    interrupts=2;
    wake=POLLIN;
    CHECK(wait_writer(5) && !interrupts);
    clock_us=0;
    interrupts=3;
    CHECK(!wait_writer(5) && !interrupts);
    clock_us=0;
    wake=POLLIN|POLLERR;
    CHECK(!wait_writer(5));
    wake=0;
    CHECK(!wait_writer(5));
    struct pollfd fds[2]={{5,POLLIN,0},{6,POLLIN,0}};
    interrupts=1;
    flush_error=EAGAIN;
    wake=POLLOUT;
    CHECK(wait_events(NULL,fds) && !interrupts);
    flush_error=0;
    wake=POLLIN;
    CHECK(wait_events(NULL,fds));
    wake=POLLHUP;
    CHECK(!wait_events(NULL,fds));
    poll_error=EBADF;
    CHECK(!wait_events(NULL,fds));
    puts("Verified interrupted DMA-BUF waits, deadline and Wayland socket backpressure");
}
#ifdef LUMINUX_COMPARE_WLR_SHM
static void check_screencopy(void) {
    int fd=memfd_create("test-pair",MFD_ALLOW_SEALING);
    CHECK(fd>=0 && ftruncate(fd,2*SLOT_BYTES)==0);
    CHECK(!map_pair(fd)); // Android must prevent later truncation.
    CHECK(fcntl(fd,F_ADD_SEALS,F_SEAL_SHRINK)==0);
    pair_view=map_pair(fd);
    uint8_t *p=mmap(NULL,2*SLOT_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    CHECK(pair_view && p!=MAP_FAILED);
    paired=1;
    previous=64;
    width=1920;
    height=1080;
    const uint64_t full=(UINT64_C(1)<<60)-1;
    initial=1;
    finish_damage(64);
    CHECK(tiles[0]==full && tiles[33]==full);
    initial=0;
    changed=0;
    finish_damage(64);
    CHECK(tiles[0]==1 && !tiles[33]); // No changes, still acknowledge.
    p[0]=1;
    p[SLOT_BYTES-1]=2;
    p[SLOT_BYTES+32*4]=3;
    p[width*4+64*4]=4;
    p[SLOT_BYTES+60*4*width+300*4]=5;
    damage(NULL,NULL,0,0,width,height);
    finish_damage(64);
    CHECK(tiles[0]==7 && tiles[1]==(UINT64_C(1)<<9) && tiles[33]==(UINT64_C(1)<<59));
    for (unsigned i=2;i<33;i++) CHECK(!tiles[i]);
    // A precise compositor mask must be preserved without scanning.
    memset(tiles,0,sizeof(tiles));
    damage(NULL,NULL,7,8,9,10);
    finish_damage(64);
    CHECK(tiles[0]==1 && !tiles[1] && !tiles[33]);
    finish_damage(66);
    CHECK(tiles[0]==full && tiles[33]==full);
    path=EXT_SHM;
    finish_damage(64);
    CHECK(tiles[0]==full && tiles[33]==full);
    path=WLR_SHM;
    bad_damage=1;
    finish_damage(64);
    CHECK(tiles[0]==full && tiles[33]==full);
    bad_damage=0;
    memset(p,0x72,SLOT_BYTES);
    finish_damage(64);
    CHECK(tiles[0]==full && tiles[33]==full);
    munmap(p,2*SLOT_BYTES);
    munmap((void *)pair_view,2*SLOT_BYTES);
    pair_view=NULL;
    close(fd);
    puts("Verified sealed screencopy comparison, sparse updates, heartbeat and full refresh");
}
#endif
// Bad or interrupted direct submissions must start a fresh parent history
// without releasing the preceding image underneath an Android consumer.
static void check_cutefish(void) {
    int fd=memfd_create("test-direct",MFD_ALLOW_SEALING);
    CHECK(fd>=0 && ftruncate(fd,2*SLOT_BYTES)==0);
    memory=fd;
    CHECK(connect_cutefish()==-1);
    CHECK(fcntl(fd,F_ADD_SEALS,F_SEAL_SHRINK)==0);
    CHECK(connect_cutefish()==-1);
    close(fd);
    fd=memfd_create("test-direct-small",MFD_ALLOW_SEALING);
    CHECK(fd>=0 && ftruncate(fd,SLOT_BYTES)==0);
    memory=fd;
    CHECK(fcntl(fd,F_ADD_SEALS,F_SEAL_SHRINK|F_SEAL_GROW)==0);
    CHECK(connect_cutefish()==-1);
    close(fd);
    width=1920;
    height=1080;
    for (int test=0;test<5;test++) {
        int pair[2];
        CHECK(socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK,0,pair)==0);
        shell_fd=pair[0];
        path=CUTEFISH_DIRECT;
        held=1;
        slot=pending=1;
        initial=queued=0;
        uint32_t msg[]={1,1856,1024,64,56,39};
        if (test==0) msg[0]=0;          // wrong slot
        if (test==1) msg[3]++;          // outside frame
        if (test==2) msg[4]=0;          // empty damage
        if (test==4) {
            held=3;
            pending=0;
            cutefish_event(POLLHUP);
        } else {
            size_t len=sizeof(msg)-(test==3);
            CHECK(send(pair[1],msg,len,0)==(ssize_t)len);
            cutefish_event(POLLIN);
        }
        CHECK(shell_fd<0 && path==WLR_RECOVERY && initial && queued==pending);
        CHECK(slot==1 && held==(test==4 ? 3 : 1) && !release_slot);
        close(pair[1]);
    }
    slot=held=bad_damage=0;
    path=WLR_SHM;
    puts("Verified direct buffer seals, malformed frame rejection and retained credits");
}
int main(void) {
    check_waits();
    check_cutefish();
#ifdef LUMINUX_COMPARE_WLR_SHM
    check_screencopy();
#endif
    const unsigned sizes[]={720,900,1080};
    for (unsigned i=0;i<3;i++) {
        height=sizes[i];
        width=height*16/9;
        unsigned pitch=width*4+256;
        size_t bytes=width*height*4;
        uint8_t *src=calloc(height,pitch), *dst=calloc(2,bytes);
        CHECK(src && dst);
        memset(prior,0,sizeof(prior));
        for (unsigned frame=0;frame<9;frame++) {
            initial=frame==0;
            changed=0;
            memset(tiles,0,sizeof(tiles));
            if (initial) memset(src,0x3b,pitch*height);
            unsigned x=(frame%2) ? 17 : width-67, y=(frame%3) ? 12 : height-41;
            damage(NULL,NULL,x,y,67,41);
            for (unsigned j=y;j<y+41;j++) memset(src+j*pitch+x*4,0x40+frame,67*4);
            uint8_t *target=dst+bytes*(frame%2);
            copy_tiles(target,src,pitch);
            for (unsigned row=0;row<height;row++)
                CHECK(!memcmp(src+row*pitch,target+row*width*4,width*4));
        }
        free(src);
        free(dst);
    }
    copy_time=990000;
    CHECK(delivery_time(0,1,1000,1000100)==99);
    CHECK(delivery_time(0,1,1000,1000000)==-1);
    CHECK(delivery_time(0,0,989999000,1000100)==-1);
    CHECK(delivery_time(0,0,1000000000,1000100)==-1);
    CHECK(!sync_read(DMA_BUF_SYNC_START));
    puts("Verified padded linear tile history, unavailable sync and capture timestamps");
}
C
cc -O2 -Wall -Werror $compare -I. /tmp/check-copy.c ./*.c -lwayland-client -lxkbcommon -lgbm \
    -Wl,--wrap=poll,--wrap=clock_gettime,--wrap=wl_display_flush -o /tmp/check-copy
/tmp/check-copy
cd /out/guest
strip luminux-wl
if [ "${1:-alpine}" = debian ]; then
    sha256sum luminux-wl > luminux-wl.sha256
    exit 0
fi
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
