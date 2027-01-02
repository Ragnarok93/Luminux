// SPDX-License-Identifier: GPL-3.0-or-later
// Android owns the sealed wl_shm storage. Request 8 alternates two fixed
// slots, allowing Android to consume one image while we capture the next.
// Request 9 starts a stream with two credits. Android returns each slot
// explicitly (10/11). Only one screencopy may be outstanding at a time.
#define _GNU_SOURCE
#include <wayland-client.h>
#include <gbm.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <linux/dma-buf.h>
#include "linux-dmabuf-v1.h"
#include "ext-image-capture-source-v1.h"
#include "ext-image-copy-capture-v1.h"
#include <xkbcommon/xkbcommon.h>
#include "wlr-screencopy-unstable-v1.h"
#include "wlr-virtual-pointer-unstable-v1.h"
#include "virtual-keyboard-unstable-v1.h"
#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <time.h>
#include <arpa/inet.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"Wayland bridge failed at %d: %s\n",__LINE__,#x); exit(1); } } while (0)
static struct wl_shm *shm;
static struct wl_seat *seat;
static struct wl_output *output;
static struct zwlr_screencopy_manager_v1 *capture;
static struct zwlr_virtual_pointer_manager_v1 *pointers;
static struct zwp_virtual_keyboard_manager_v1 *keyboards;
static struct zwlr_virtual_pointer_v1 *pointer;
static struct zwp_virtual_keyboard_v1 *keyboard;
static struct xkb_keymap *map;
static struct xkb_state *keys;
#define SLOT_BYTES (1920*1080*4)
static struct wl_buffer *buffers[2];
static unsigned paired, slot;
static uint64_t request_time, copy_time;
// Request 12 negotiates persistent ext-image-copy capture. Never pass
// a guest DRM descriptor, offset or stride to the Android process.
static int streaming, extended, queued;
static enum { WLR_SHM, EXT_SHM, EXT_DMA, WLR_RECOVERY, EXT_RECOVERY, CUTEFISH_DIRECT } path;
static int cutefish, shell_fd=-1;
static unsigned shell_width,shell_height;
// A direct desktop can remain perfectly still indefinitely. Only time the
// first frame or an input response, and only once a writable slot is granted.
static uint64_t direct_deadline;
static int direct_input, direct_probed, direct_retiring, direct_stalled;
static const char stalled_path[]="/tmp/cutefish.stalled";
static struct ext_output_image_capture_source_manager_v1 *sources;
static struct ext_image_copy_capture_manager_v1 *copies;
static struct zwp_linux_dmabuf_v1 *linux_dma;
static unsigned held,release_slot;
static uint64_t last_ready;
static uint32_t rearm_us;
static int client, memory, pending, initial=1, probe, dmabuf;
static unsigned width,height,format,flipped;
typedef struct zwlr_screencopy_frame_v1 Frame;
// Request 6 appends one little-endian 64-bit mask per 32 scanlines.
// A bit covers 32 columns. The negotiated bounds cap the payload at 272 B.
static uint64_t tiles[34];
static unsigned previous, with_tiles, changed, bad_damage, dynamic, retries;
#ifdef LUMINUX_COMPARE_WLR_SHM
static const uint8_t *pair_view;
#endif
static void capture_next(void);
static uint64_t now_us(void) {
    struct timespec t;
    CHECK(clock_gettime(CLOCK_MONOTONIC,&t)==0);
    return (uint64_t)t.tv_sec*1000000 + t.tv_nsec/1000;
}
static uint32_t elapsed_us(uint64_t start,uint64_t end) {
    // copy_with_damage may legitimately wait for hours on an idle desktop.
    return end-start>INT32_MAX ? INT32_MAX : (uint32_t)(end-start);
}
// Queue the next capture directly in the ready callback when possible.
// Wait for a release if Android still holds both frames. No extra copy,
// queue growth, or dependence on an Android-vs-Linux clock offset.
static void schedule_capture(void) {
    if (pending || (held & (1u<<slot))) return;
    pending=1;
    retries=0;
    request_time=now_us();
    rearm_us=last_ready ? elapsed_us(last_ready,request_time) : 0;
    queued=1;
}
static void damage(void *data,Frame *f,uint32_t x,uint32_t y,uint32_t w,uint32_t h) {
    if (!w || !h || x>=width || y>=height || w>width-x || h>height-y) {
        bad_damage=1;
        return;
    }
    uint64_t mask=((UINT64_C(1)<<((x+w+31)/32))-1) & (~UINT64_C(0)<<(x/32));
    for (unsigned row=y/32; row<=(y+h-1)/32; row++) tiles[row]|=mask;
    changed=1;
}
static void global(void *data, struct wl_registry *r,uint32_t id,const char *name,uint32_t version) {
#define BIND(var,type,v) if (!var && !strcmp(name,#type) && version>=v) var=wl_registry_bind(r,id,&type##_interface,v)
    if (!strcmp(name,"zwp_linux_dmabuf_v1")) dmabuf=1;
    BIND(sources,ext_output_image_capture_source_manager_v1,1);
    BIND(copies,ext_image_copy_capture_manager_v1,1);
    BIND(linux_dma,zwp_linux_dmabuf_v1,3);
    BIND(output,wl_output,1);
    BIND(shm,wl_shm,1);
    BIND(seat,wl_seat,1);
    BIND(capture,zwlr_screencopy_manager_v1,2);
    BIND(pointers,zwlr_virtual_pointer_manager_v1,1);
    BIND(keyboards,zwp_virtual_keyboard_manager_v1,1);
}
static void removed(void *data,struct wl_registry *r,uint32_t id) {}
static const struct wl_registry_listener registry_events={global,removed};

static void reset_buffers(void) {
    for (unsigned i=0;i<2;i++) {
        if (buffers[i]) wl_buffer_destroy(buffers[i]);
        buffers[i]=NULL;
    }
    initial=1;
}
static void configure(void *data,Frame *f,uint32_t fmt,uint32_t w,uint32_t h,uint32_t stride) {
    if (dynamic && (w!=width || h!=height)) {
        CHECK((h==720 || h==900 || h==1080) && w==h*16/9);
        // Keep slot parity. Android may still be reading the preceding
        // image at its old size in the other half of the same memfd.
        reset_buffers();
        width=w;
        height=h;
    }
    CHECK(w==width && h==height && stride==4*w);
    CHECK(fmt==WL_SHM_FORMAT_XRGB8888 || fmt==WL_SHM_FORMAT_ARGB8888 ||
          fmt==WL_SHM_FORMAT_XBGR8888 || fmt==WL_SHM_FORMAT_ABGR8888);
    if (!buffers[0]) {
        format=fmt;
        unsigned length=paired ? SLOT_BYTES*2 : stride*h;
        struct stat st;
        CHECK(fstat(memory,&st)==0 && st.st_size>=length);
        struct wl_shm_pool *pool=wl_shm_create_pool(shm,memory,length);
        CHECK(pool);
        for (unsigned i=0;i<(paired ? 2 : 1);i++) {
            buffers[i]=wl_shm_pool_create_buffer(pool,i*SLOT_BYTES,w,h,stride,fmt);
            CHECK(buffers[i]);
        }
        wl_shm_pool_destroy(pool);
    }
    CHECK(format==fmt);
    if (!f) return;
    if (paired) copy_time=now_us();
    // Screencopy fills the entire destination. Damage describes what changed
    // since the last ready frame for this manager, independent of the slot.
    if(initial) zwlr_screencopy_frame_v1_copy(f,buffers[slot]);
    else zwlr_screencopy_frame_v1_copy_with_damage(f,buffers[slot]);
}
static void flags(void *data,Frame *f,uint32_t value) { flipped=value&1; }
#ifdef LUMINUX_COMPARE_WLR_SHM
// On Debian the legacy screencopy protocol can return whole-output damage
// for a tiny change. Both slots already contain complete consecutive images.
// Reading the previous slot alongside Android needs no new image or writes.
static const uint8_t *map_pair(int fd) {
    int seals=fcntl(fd,F_GET_SEALS);
    struct stat st;
    if (seals<0 || !(seals&F_SEAL_SHRINK) || fstat(fd,&st) || st.st_size<2*SLOT_BYTES)
        return NULL;
    void *p=mmap(NULL,2*SLOT_BYTES,PROT_READ,MAP_SHARED,fd,0);
    return p==MAP_FAILED ? NULL : p;
}
static void narrow_full_damage(unsigned rows,uint64_t full) {
    if (!pair_view || !paired || (path!=WLR_SHM && path!=WLR_RECOVERY)) return;
    for (unsigned i=0;i<rows;i++) if (tiles[i]!=full) return;
    uint64_t exact[34]={0};
    unsigned dirty=0;
    const unsigned limit=(rows*((width+31)/32)+1)/2;
    const uint8_t *a=pair_view,*b=a+SLOT_BYTES;
    for (unsigned y=0;y<height;y++,a+=width*4,b+=width*4) {
        // Compare each contiguous run of still-clean tiles as a single
        // span. Only split a run when there is a difference on this line.
        uint64_t todo=full & ~exact[y/32];
        while (todo) {
            unsigned first=__builtin_ctzll(todo);
            unsigned next=first+__builtin_ctzll(~(todo>>first));
            todo&=~UINT64_C(0)<<next;
            unsigned end=next*32<width ? next*32 : width;
            if (!memcmp(a+first*128,b+first*128,(end-first*32)*4)) continue;
            for (unsigned i=first;i<next;i++) {
                unsigned len=end-i*32;
                if (next>first+1 && !memcmp(a+i*128,b+i*128,len<32 ? len*4 : 128)) continue;
                exact[y/32]|=UINT64_C(1)<<i;
                // Keep full damage for broad changes and stop scanning.
                if (++dirty>=limit) return;
            }
        }
    }
    // Empty masks mean "unknown" to the receiver. A conservative single
    // tile keeps the existing heartbeat and credit/release protocol intact.
    if (!dirty) exact[0]=1;
    memcpy(tiles,exact,rows*sizeof(*tiles));
}
#endif
static void finish_damage(unsigned reply) {
    unsigned rows=(height+31)/32;
    uint64_t full=(UINT64_C(1)<<((width+31)/32))-1;
    int reset=initial || previous!=reply || flipped || bad_damage;
    if (reset || !changed) {
        for (unsigned i=0;i<rows;i++) tiles[i]=full;
    }
#ifdef LUMINUX_COMPARE_WLR_SHM
    if (!reset) narrow_full_damage(rows,full);
#endif
}
// Headless wlroots timestamps the output commit before its capture
// callbacks. Only split the wait when both clocks agree on the interval.
static int32_t delivery_time(uint32_t hi,uint32_t lo,uint32_t ns,uint64_t end) {
    uint64_t sec=((uint64_t)hi<<32)|lo;
    if (ns>=1000000000 || sec>end/1000000) return -1;
    uint64_t commit=sec*1000000+ns/1000;
    if (commit<copy_time || commit>end || end-commit>INT32_MAX) return -1;
    return (int32_t)(end-commit);
}
static void publish(uint32_t a,uint32_t b,uint32_t c,uint32_t readback_us) {
    unsigned char reply=0x40 | flipped | (format==WL_SHM_FORMAT_XBGR8888 || format==WL_SHM_FORMAT_ABGR8888 ? 2:0);
    if (probe) {
        puts(dmabuf ? "dmabuf" : "shm");
        exit(0);
    }
    if (with_tiles) finish_damage(reply);
    uint64_t ready_time=paired ? now_us() : 0;
    unsigned char packet[20+sizeof(tiles)]={reply};
    size_t length=1;
    if (dynamic) packet[length++]=height==720 ? 0 : height==900 ? 1 : 2;
    if (paired) {
        packet[length++]=slot;
        uint32_t timing[]={elapsed_us(request_time,copy_time),elapsed_us(copy_time,ready_time)};
        memcpy(packet+length,timing,sizeof(timing)); // ARM64 little endian
        length+=sizeof(timing);
        if (streaming) {
            memcpy(packet+length,&rearm_us,sizeof(rearm_us));
            length+=sizeof(rearm_us);
            if (extended) {
                packet[length++]=path;
                int32_t after=path==CUTEFISH_DIRECT ?
                    (readback_us<=timing[1] ? (int32_t)readback_us : -1) : delivery_time(a,b,c,ready_time);
                memcpy(packet+length,&after,sizeof(after));
                length+=sizeof(after);
            }
            held|=1u<<slot;
            last_ready=ready_time;
        }
        slot^=1;
    }
    if (with_tiles) {
        unsigned rows=(height+31)/32;
        memcpy(packet+length,tiles,rows*sizeof(uint64_t)); // ARM64 little endian
        length+=rows*sizeof(uint64_t);
    }
    for (size_t offset=0;offset<length;) {
        ssize_t sent=write(client,packet+offset,length-offset);
        if (sent<0 && errno==EINTR) continue;
        CHECK(sent>0);
        offset+=(size_t)sent;
    }
    previous=with_tiles ? reply : 0;
    pending=initial=0;
    if (streaming) schedule_capture();
}
static void ready(void *data,Frame *f,uint32_t a,uint32_t b,uint32_t c) {
    zwlr_screencopy_frame_v1_destroy(f);
    publish(a,b,c,0);
}
static void failed(void *data,Frame *f) {
    // A mode change can invalidate a copy already waiting for damage.
    zwlr_screencopy_frame_v1_destroy(f);
    if (dynamic && retries++<2) {
        initial=1;
        capture_next();
        return;
    }
    fputs("Wayland capture failed\n",stderr);
    exit(1);
}
static const struct zwlr_screencopy_frame_v1_listener callbacks={
    .buffer=configure,.flags=flags,.ready=ready,.failed=failed,.damage=damage
};

static void legacy_capture(void) {
    changed=bad_damage=flipped=0;
    memset(tiles,0,sizeof(tiles));
    Frame *f=zwlr_screencopy_manager_v1_capture_output(capture,1,output);
    CHECK(f && zwlr_screencopy_frame_v1_add_listener(f,&callbacks,NULL)==0);
}

// Only the optional nested shell can write directly into Android's two
// slots. Keep the parent Wayland connection for input and mode changes.
// Never grant a slot until the compositor has accepted the descriptor.
static int connect_cutefish(void) {
    int seals=fcntl(memory,F_GET_SEALS);
    struct stat st;
    const int required=F_SEAL_SHRINK|F_SEAL_GROW;
    if (seals<0 || (seals&required)!=required || fstat(memory,&st) ||
        !S_ISREG(st.st_mode) || st.st_size!=2*SLOT_BYTES) return -1;

    // Android may send request 12 while the shell is still probing EGL.
    // Wait for the *final* candidate before handing out a writable fd.
    uint64_t deadline=now_us()+75000000;
    while (lstat("/tmp/native-cutefish.ready",&st)) {
        if (errno!=ENOENT || now_us()>=deadline) return -1;
        struct pollfd peer={client,0,0};
        int n=poll(&peer,1,50);
        if (n>0 || (n<0 && errno!=EINTR)) return -1;
    }
    struct sockaddr_un addr={.sun_family=AF_UNIX,.sun_path="/tmp/cutefish.frames"};
    if (!S_ISREG(st.st_mode) || lstat(addr.sun_path,&st) || !S_ISSOCK(st.st_mode)) return -1;
    int fd=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    if (fd<0) return -1;
    char tag='F';
    union { struct cmsghdr align; unsigned char bytes[CMSG_SPACE(sizeof(int))]; } control={0};
    struct iovec vec={&tag,1};
    struct msghdr msg={.msg_iov=&vec,.msg_iovlen=1,.msg_control=control.bytes,
                       .msg_controllen=sizeof(control.bytes)};
    struct cmsghdr *c=CMSG_FIRSTHDR(&msg);
    c->cmsg_level=SOL_SOCKET;
    c->cmsg_type=SCM_RIGHTS;
    c->cmsg_len=CMSG_LEN(sizeof(int));
    memcpy(CMSG_DATA(c),&memory,sizeof(int));
    if (!connect(fd,(struct sockaddr *)&addr,sizeof(addr)) && sendmsg(fd,&msg,MSG_NOSIGNAL)==1) {
        struct pollfd ack={fd,POLLIN,0};
        deadline=now_us()+2000000;
        uint64_t now;
        while ((now=now_us())<deadline) {
            int n=poll(&ack,1,(int)((deadline-now+999)/1000));
            if (n<0 && errno==EINTR) continue;
            if (n==1 && ack.revents==POLLIN && recv(fd,&tag,1,MSG_TRUNC)==1 && tag=='A') return fd;
            break;
        }
    }
    close(fd);
    return -1;
}

static void pause_cutefish(void) {
    direct_deadline=0;
    direct_input=direct_probed=direct_retiring=0;
    if (direct_stalled) {
        unlink(stalled_path);
        direct_stalled=0;
    }
    path=WLR_RECOVERY;
    // The first parent frame replaces the whole image. Preserve slot
    // parity and both Android credits, including when neither is free.
    reset_buffers();
}

static void leave_cutefish(void) {
    close(shell_fd);
    shell_fd=-1;
    pause_cutefish();
}

static void expect_direct_frame(void) {
    if (shell_fd<0 || path!=CUTEFISH_DIRECT || direct_retiring) return;
    direct_input=1;
    if (pending && !queued && !direct_deadline)
        direct_deadline=now_us()+2000000;
}

static int direct_timeout(void) {
    if (!direct_deadline) return -1;
    uint64_t now=now_us();
    return now>=direct_deadline ? 0 : (int)((direct_deadline-now+999)/1000);
}

static void service_direct_timeout(void) {
    if (direct_timeout()!=0) return;
    if (direct_retiring) {
        // Exiting the bridge would also kill the session and its unsaved
        // documents. Let Android offer recovery controls once instead.
        direct_deadline=0;
        fputs("Cutefish compositor is unresponsive. Session retained.\n",stderr);
        int fd=open(stalled_path,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK,0600);
        if (fd>=0) {
            direct_stalled=1;
            close(fd);
        }
        return;
    }
    // Input may have legitimately caused no damage. Ask the compositor
    // for a real full redraw under the existing grant, never a second one.
    if (!direct_probed && send(shell_fd,"P",1,MSG_NOSIGNAL)==1) {
        direct_probed=1;
        direct_deadline=now_us()+3000000;
        return;
    }
    // A timed-out renderer can still own a writable mapping. Signal EOF
    // to switch it to the parent surface. Wait for the peer to relinquish
    // its grant before allowing labwc to write to the same slot.
    direct_deadline=now_us()+5000000;
    direct_retiring=1;
    fputs("Direct Cutefish redraw timed out, switching to labwc capture\n",stderr);
    shutdown(shell_fd,SHUT_WR);
}

static void cutefish_event(short events) {
    // One packet per grant, ARM64 little endian. Only the bounds of the
    // visible change are sent, not the older slot's repair rectangle.
    uint32_t frame[6];
    ssize_t n=events==POLLIN ? recv(shell_fd,frame,sizeof(frame),MSG_TRUNC) : -1;
    if (n==1 && *(unsigned char *)frame=='S' && path==CUTEFISH_DIRECT && !direct_retiring) {
        // The shell has committed its scaled parent and relinquished any
        // outstanding grant. No writes to the shared slots until resumed.
        pause_cutefish();
        if (pending) queued=1;
        return;
    }
    if (path!=CUTEFISH_DIRECT) {
        // A paused peer closed. A parent copy may still be in flight.
        close(shell_fd);
        shell_fd=-1;
        return;
    }
    if (pending && !queued && n==sizeof(frame) && frame[0]==slot) {
        if (direct_retiring) return; // Late reply. Wait for the parent commit.
        changed=bad_damage=flipped=0;
        memset(tiles,0,sizeof(tiles));
        damage(NULL,NULL,frame[1],frame[2],frame[3],frame[4]);
        if (!bad_damage) {
            direct_deadline=0;
            direct_input=direct_probed=0;
            format=WL_SHM_FORMAT_XRGB8888;
            publish(0,0,0,frame[5]);
            return;
        }
    }
    leave_cutefish();
    if (pending) queued=1;
}

// One reusable compositor target. Android gets the same two independent,
// sealed SHM slots as before. No Android buffer layout is assumed here.
typedef struct ext_image_copy_capture_session_v1 Session;
typedef struct ext_image_copy_capture_frame_v1 Copy;
typedef struct zwp_linux_buffer_params_v1 Params;
static struct wl_display *display;
static Session *session;
static Copy *inflight;
static int stopped, fallback, initialized;
static uint32_t stamp[3],transform;

struct constraints {
    unsigned w,h,linear;
    uint32_t shm;
    int has_shm;
    dev_t dev;
};
static struct constraints caps, incoming, allocated;
static unsigned importable;
static void size_event(void *p,Session *s,uint32_t w,uint32_t h) {
    incoming.w=w;
    incoming.h=h;
}
static void shm_event(void *p,Session *s,uint32_t fmt) {
    if (fmt==WL_SHM_FORMAT_XRGB8888 || fmt==WL_SHM_FORMAT_ARGB8888 ||
        fmt==WL_SHM_FORMAT_XBGR8888 || fmt==WL_SHM_FORMAT_ABGR8888) {
        incoming.shm=fmt;
        incoming.has_shm=1;
    }
}
static void device_event(void *p,Session *s,struct wl_array *dev) {
    if (dev->size==sizeof(dev_t)) memcpy(&incoming.dev,dev->data,sizeof(dev_t));
}
static unsigned rgb_format(uint32_t fmt) {
    return fmt==GBM_FORMAT_XRGB8888 ? 1 : fmt==GBM_FORMAT_ARGB8888 ? 2 : 0;
}
static void format_event(void *p,Session *s,uint32_t fmt,struct wl_array *mods) {
    for (size_t i=0;i+8<=mods->size;i+=8) {
        uint64_t mod;
        memcpy(&mod,(uint8_t *)mods->data+i,8);
        if (mod==0) incoming.linear|=rgb_format(fmt);
    }
}
static void constraints_done(void *p,Session *s) {
    caps=incoming;
    incoming=(struct constraints){0};
}
static void stop_event(void *p,Session *s) {
    stopped=1;
    if (inflight) {
        ext_image_copy_capture_frame_v1_destroy(inflight);
        inflight=NULL;
        queued=1;
    }
}
static const struct ext_image_copy_capture_session_v1_listener constraints_events={
    .buffer_size=size_event,.shm_format=shm_event,.dmabuf_device=device_event,
    .dmabuf_format=format_event,.done=constraints_done,.stopped=stop_event
};
static void old_format(void *p,struct zwp_linux_dmabuf_v1 *d,uint32_t fmt) {}
static void modifier(void *p,struct zwp_linux_dmabuf_v1 *d,uint32_t fmt,uint32_t hi,uint32_t lo) {
    if (!hi && !lo) importable|=rgb_format(fmt);
}
static const struct zwp_linux_dmabuf_v1_listener dma_events={.format=old_format,.modifier=modifier};

static struct {
    int drm,fd;
    struct gbm_device *device;
    struct gbm_bo *bo;
    struct wl_buffer *image;
    uint8_t *src,*dst;
    size_t length;
    unsigned pitch;
} gpu={.drm=-1,.fd=-1};
static uint64_t prior[34];

static void free_gpu(void) {
    if (gpu.image) wl_buffer_destroy(gpu.image);
    if (gpu.src && gpu.src!=MAP_FAILED) munmap(gpu.src,gpu.length);
    if (gpu.dst && gpu.dst!=MAP_FAILED) munmap(gpu.dst,2*SLOT_BYTES);
    if (gpu.fd>=0) close(gpu.fd);
    if (gpu.bo) gbm_bo_destroy(gpu.bo);
    if (gpu.device) gbm_device_destroy(gpu.device);
    if (gpu.drm>=0) close(gpu.drm);
    memset(&gpu,0,sizeof(gpu));
    gpu.drm=gpu.fd=-1;
}
static void imported(void *p,Params *params,struct wl_buffer *image) { gpu.image=image; }
static void rejected(void *p,Params *params) {}
static const struct zwp_linux_buffer_params_v1_listener params_events={.created=imported,.failed=rejected};
static int allocate_gpu(unsigned formats) {
    const char *node=getenv("WLR_RENDER_DRM_DEVICE");
    if (!node || (strcmp(node,"/dev/dri/renderD128") && strcmp(node,"/dev/dri/renderD129"))) return 0;
    gpu.drm=open(node,O_RDWR|O_CLOEXEC|O_NOFOLLOW);
    struct stat st;
    if (gpu.drm<0 || fstat(gpu.drm,&st) || !S_ISCHR(st.st_mode) || st.st_rdev!=caps.dev) return 0;
    gpu.device=gbm_create_device(gpu.drm);
    if (!gpu.device) return 0;

    // Require a single explicit LINEAR plane accepted by both protocols.
    // An implicit modifier, even for 32-bit RGB, may hide tiled storage.
    uint64_t linear=0;
    uint32_t fmt=(formats&1) ? GBM_FORMAT_XRGB8888 : GBM_FORMAT_ARGB8888;
    gpu.bo=gbm_bo_create_with_modifiers2(gpu.device,width,height,fmt,&linear,1,GBM_BO_USE_RENDERING);
    if (!gpu.bo || gbm_bo_get_modifier(gpu.bo)!=linear || gbm_bo_get_plane_count(gpu.bo)!=1 ||
        gbm_bo_get_offset(gpu.bo,0)!=0 || gbm_bo_get_format(gpu.bo)!=fmt) return 0;
    gpu.pitch=gbm_bo_get_stride(gpu.bo);
    if (gpu.pitch<width*4 || gpu.pitch>16384) return 0;
    gpu.length=(size_t)gpu.pitch*height;
    gpu.fd=gbm_bo_get_fd(gpu.bo);
    if (gpu.fd<0 || lseek(gpu.fd,0,SEEK_END)<(off_t)gpu.length || lseek(gpu.fd,0,SEEK_SET)<0) return 0;
    gpu.src=mmap(NULL,gpu.length,PROT_READ,MAP_SHARED,gpu.fd,0);
    if (gpu.src==MAP_FAILED) return 0;
    if (fstat(memory,&st) || st.st_size<2*SLOT_BYTES) return 0;
    gpu.dst=mmap(NULL,2*SLOT_BYTES,PROT_WRITE,MAP_SHARED,memory,0);
    if (gpu.dst==MAP_FAILED) return 0;
    // Use asynchronous import. A compositor import rejection must be
    // recoverable without terminating the user's running desktop.
    Params *params=zwp_linux_dmabuf_v1_create_params(linux_dma);
    CHECK(params && zwp_linux_buffer_params_v1_add_listener(params,&params_events,NULL)==0);
    zwp_linux_buffer_params_v1_add(params,gpu.fd,0,0,gpu.pitch,0,0);
    zwp_linux_buffer_params_v1_create(params,width,height,fmt,0);
    CHECK(wl_display_roundtrip(display)>=0);
    zwp_linux_buffer_params_v1_destroy(params);
    if (!gpu.image) return 0;
    format=fmt==GBM_FORMAT_XRGB8888 ? WL_SHM_FORMAT_XRGB8888 : WL_SHM_FORMAT_ARGB8888;
    return 1;
}

static int sync_read(uint64_t flags) {
    struct dma_buf_sync access={.flags=flags|DMA_BUF_SYNC_READ};
    for (int i=0;i<8;i++) {
        if (ioctl(gpu.fd,DMA_BUF_IOCTL_SYNC,&access)==0) return 1;
        if (errno!=EINTR && errno!=EAGAIN) break;
    }
    return 0;
}
// The GPU target was last used one frame ago, but each Android slot is
// two frames old. Include the previous update and coalesce adjacent tiles.
static void copy_tiles(uint8_t *dst,const uint8_t *src,unsigned pitch) {
    unsigned rows=(height+31)/32;
    uint64_t full=(UINT64_C(1)<<((width+31)/32))-1;
    for (unsigned row=0;row<rows;row++) {
        uint64_t dirty=initial || !changed || bad_damage ? full : tiles[row];
        uint64_t bits=dirty|prior[row];
        prior[row]=dirty;
        while (bits) {
            unsigned left=__builtin_ctzll(bits);
            unsigned right=left+__builtin_ctzll(~(bits>>left));
            unsigned end=right*32<width ? right*32 : width;
            for (unsigned y=row*32;y<(row+1)*32 && y<height;y++)
                memcpy(dst+(size_t)y*width*4+left*128,src+(size_t)y*pitch+left*128,(end-left*32)*4);
            bits&=(~UINT64_C(0))<<right;
        }
    }
}
static int wait_writer(int fd) {
    // A signal is not a GPU failure. Keep a single deadline across retries
    // so a stream of signals cannot indefinitely postpone recovery.
    const uint64_t deadline=now_us()+250000;
    int ms=250;
    struct pollfd writer={fd,POLLIN,0};
    for (;;) {
        int result=poll(&writer,1,ms);
        if (result>=0) return result==1 && writer.revents==POLLIN;
        if (errno!=EINTR) return 0;
        uint64_t now=now_us();
        if (now>=deadline) return 0;
        ms=(int)((deadline-now+999)/1000);
    }
}
static int read_gpu(void) {
    // A Wayland ready event can precede GPU completion. Wait for the
    // DMA-BUF writer fence, then bracket CPU access for cache coherency.
    if (!wait_writer(gpu.fd) || !sync_read(DMA_BUF_SYNC_START)) return 0;
    copy_tiles(gpu.dst+slot*SLOT_BYTES,gpu.src,gpu.pitch);
    return sync_read(DMA_BUF_SYNC_END);
}
static void frame_transform(void *p,Copy *f,uint32_t value) { transform=value; }
static void frame_damage(void *p,Copy *f,int32_t x,int32_t y,int32_t w,int32_t h) {
    damage(NULL,NULL,x,y,w,h);
}
static void frame_stamp(void *p,Copy *f,uint32_t hi,uint32_t lo,uint32_t ns) {
    stamp[0]=hi;
    stamp[1]=lo;
    stamp[2]=ns;
}
static void frame_ready(void *p,Copy *f) {
    ext_image_copy_capture_frame_v1_destroy(f);
    inflight=NULL;
    if (transform!=WL_OUTPUT_TRANSFORM_NORMAL || bad_damage || (gpu.image && !read_gpu())) {
        // No partially written image is published. Retry the same slot with
        // a full update, even if the desktop has stopped changing.
        fputs("Image capture sync or layout failed, using screencopy\n",stderr);
        stopped=queued=1;
        return;
    }
    publish(stamp[0],stamp[1],stamp[2],0);
}
static void frame_failed(void *p,Copy *f,uint32_t reason) {
    ext_image_copy_capture_frame_v1_destroy(f);
    inflight=NULL;
    if (reason==EXT_IMAGE_COPY_CAPTURE_FRAME_V1_FAILURE_REASON_BUFFER_CONSTRAINTS && retries++<2) {
        initialized=0;
    } else {
        fprintf(stderr,"Image capture failed (%u), using screencopy\n",reason);
        stopped=1;
    }
    queued=1;
}
static const struct ext_image_copy_capture_frame_v1_listener frame_events={
    .transform=frame_transform,.damage=frame_damage,.presentation_time=frame_stamp,
    .ready=frame_ready,.failed=frame_failed
};

static int prepare_images(void) {
    if (!initialized || caps.w!=allocated.w || caps.h!=allocated.h ||
        caps.linear!=allocated.linear || caps.dev!=allocated.dev ||
        caps.has_shm!=allocated.has_shm || caps.shm!=allocated.shm) {
        free_gpu();
        reset_buffers();
        if ((caps.h!=720 && caps.h!=900 && caps.h!=1080) || caps.w!=caps.h*16/9) return 0;
        width=caps.w;
        height=caps.h;
        allocated=caps;
        initialized=1;
        memset(prior,0,sizeof(prior));
        unsigned formats=caps.linear&importable;
        if (!fallback && linux_dma && formats && caps.dev) {
            if (allocate_gpu(formats)) {
                path=EXT_DMA;
                fprintf(stderr,"Wayland GPU capture %ux%u, linear pitch %u\n",width,height,gpu.pitch);
                return !stopped && width==caps.w && height==caps.h;
            }
            free_gpu();
            fallback=1;
            fputs("Linear DMA-BUF allocation or import rejected, using shared memory\n",stderr);
        }
        if (!caps.has_shm) return 0;
        path=fallback ? EXT_RECOVERY : EXT_SHM;
        configure(NULL,NULL,caps.shm,width,height,width*4);
    }
    return 1;
}

static void capture_next(void) {
    if (shell_fd>=0) {
        const int resume=path==WLR_RECOVERY;
        // Always complete one full parent capture first. Its ready event
        // proves there is no old writer and supplies the current geometry.
        if (resume && (initial || width!=shell_width || height!=shell_height ||
                       access("/tmp/cutefish.scaled",F_OK)==0 || errno!=ENOENT)) {
            legacy_capture();
            return;
        }
        if (resume) {
            reset_buffers();
            path=CUTEFISH_DIRECT;
        }
        char grant=(resume ? 'a' : '0')+slot;
        copy_time=now_us();
        if (send(shell_fd,&grant,1,MSG_NOSIGNAL)==1) {
            if (initial || direct_input) expect_direct_frame();
            return;
        }
        leave_cutefish();
    }
    if (!extended || path==WLR_RECOVERY || !sources || !copies) {
        legacy_capture();
        return;
    }
    if (!session) {
        struct ext_image_capture_source_v1 *source=
            ext_output_image_capture_source_manager_v1_create_source(sources,output);
        CHECK(source);
        session=ext_image_copy_capture_manager_v1_create_session(copies,source,
            EXT_IMAGE_COPY_CAPTURE_MANAGER_V1_OPTIONS_PAINT_CURSORS);
        ext_image_capture_source_v1_destroy(source);
        CHECK(session && ext_image_copy_capture_session_v1_add_listener(session,&constraints_events,NULL)==0);
        CHECK(wl_display_roundtrip(display)>=0);
    }
    if (stopped || !prepare_images()) {
        ext_image_copy_capture_session_v1_destroy(session);
        session=NULL;
        free_gpu();
        reset_buffers();
        path=WLR_RECOVERY;
        legacy_capture();
        return;
    }
    changed=bad_damage=flipped=0;
    memset(tiles,0,sizeof(tiles));
    stamp[2]=UINT32_MAX;
    transform=UINT32_MAX;
    inflight=ext_image_copy_capture_session_v1_create_frame(session);
    CHECK(inflight && ext_image_copy_capture_frame_v1_add_listener(inflight,&frame_events,NULL)==0);
    ext_image_copy_capture_frame_v1_attach_buffer(inflight,gpu.image ? gpu.image : buffers[slot]);
    // Persistent GPU image: only the first request needs full client
    // damage. The compositor adds all changes since the preceding frame.
    // For alternating wl_shm images, request a complete image each time.
    if (initial || !gpu.image)
        ext_image_copy_capture_frame_v1_damage_buffer(inflight,0,0,width,height);
    copy_time=now_us();
    ext_image_copy_capture_frame_v1_capture(inflight);
}

static void init_keyboard(void) {
    struct xkb_context *ctx=xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    CHECK(ctx);
    map=xkb_keymap_new_from_names(ctx,&(struct xkb_rule_names){.layout="us"},XKB_KEYMAP_COMPILE_NO_FLAGS);
    CHECK(map);
    keys=xkb_state_new(map);
    char *text=xkb_keymap_get_as_string(map,XKB_KEYMAP_FORMAT_TEXT_V1);
    int fd=memfd_create("keymap",MFD_CLOEXEC);
    CHECK(keys && text && fd>=0);
    size_t n=strlen(text)+1;
    CHECK(write(fd,text,n)==(ssize_t)n);
    zwp_virtual_keyboard_v1_keymap(keyboard,WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1,fd,n);
    close(fd);
    free(text);
}
static void modifiers(int shift) {
    zwp_virtual_keyboard_v1_modifiers(keyboard,
        xkb_state_serialize_mods(keys,XKB_STATE_MODS_DEPRESSED)|shift,
        xkb_state_serialize_mods(keys,XKB_STATE_MODS_LATCHED),
        xkb_state_serialize_mods(keys,XKB_STATE_MODS_LOCKED),0);
}
static void key(uint32_t ms,uint32_t sym,int down) {
    for (unsigned level=0;level<=1;level++) {
        for (unsigned code=8;code<=255;code++) {
            const xkb_keysym_t *syms;
            if(xkb_keymap_key_get_syms_by_level(map,code,0,level,&syms)!=1 || syms[0]!=sym) continue;
            if(level && down) modifiers(1);
            zwp_virtual_keyboard_v1_key(keyboard,ms,code-8,down);
            xkb_state_update_key(keys,code,down?XKB_KEY_DOWN:XKB_KEY_UP);
            modifiers(level && down);
            return;
        }
    }
}
static void input(void) {
    static unsigned prev;
    unsigned char type,msg[7];
    if(read(client,&type,1)!=1) exit(0);
    if(type==9 || type==12) {
        extended=type==12;
        CHECK(!streaming && !pending);
        reset_buffers();
        streaming=paired=dynamic=with_tiles=1;
        slot=release_slot=held=0;
        if (cutefish && extended) {
            shell_width=width;
            shell_height=height;
            shell_fd=connect_cutefish();
            path=shell_fd>=0 ? CUTEFISH_DIRECT : WLR_RECOVERY;
        }
        schedule_capture();
        return;
    }
    if(type==10 || type==11) {
        CHECK(streaming && type==10+release_slot && (held & (1u<<release_slot)));
        held&=~(1u<<release_slot);
        release_slot^=1;
        schedule_capture();
        return;
    }
    if(type==3 || type==6 || type==7 || type==8) {
        CHECK(!streaming && !pending);
        if (paired!=(type==8)) {
            reset_buffers();
            paired=type==8;
            slot=0;
        }
        dynamic=type>=7;
        with_tiles=type!=3;
        schedule_capture();
        return;
    }
    CHECK(type==4 || type==5);
    int n=type==4?7:5;
    CHECK(recv(client,msg,n,MSG_WAITALL)==n);
    expect_direct_frame();
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    uint32_t ms=t.tv_sec*1000+t.tv_nsec/1000000;
    if(type==4) {
        uint32_t sym;
        memcpy(&sym,msg+3,4);
        key(ms,ntohl(sym),!!msg[0]);
    } else {
        unsigned x=msg[1]*256+msg[2],y=msg[3]*256+msg[4];
        zwlr_virtual_pointer_v1_motion_absolute(pointer,ms,x,y,width,height);
        static const unsigned buttons[]={272,274,273};
        for(unsigned i=0;i<3;i++)
            if((prev^msg[0])&(1<<i))
                zwlr_virtual_pointer_v1_button(pointer,ms,buttons[i],!!(msg[0]&(1<<i)));
        if(msg[0]&24) zwlr_virtual_pointer_v1_axis(pointer,ms,0,wl_fixed_from_int(msg[0]&8?-15:15));
        prev=msg[0];
        zwlr_virtual_pointer_v1_frame(pointer);
    }
}

static int wait_events(struct wl_display *d,struct pollfd *fds) {
    // A full Wayland socket still needs its incoming events serviced.
    // Watch writability only while bytes are pending to avoid spinning.
    fds[0].events=POLLIN;
    int flushed;
    do { flushed=wl_display_flush(d); } while (flushed<0 && errno==EINTR);
    if (flushed<0) {
        if (errno!=EAGAIN) return 0;
        fds[0].events|=POLLOUT;
    }
    int ready;
    do {
        ready=poll(fds,shell_fd>=0 ? 3 : 2,direct_timeout());
    } while (ready<0 && errno==EINTR && direct_timeout()!=0);
    if (ready<0 && errno==EINTR) {
        for (int i=0;i<(shell_fd>=0 ? 3 : 2);i++) fds[i].revents=0;
        return 1;
    }
    return ready>=0 && !(fds[0].revents&(POLLERR|POLLHUP|POLLNVAL));
}

int main(int argc,char **argv) {
    probe=argc==3 && !strcmp(argv[2],"--probe");
    cutefish=argc==3 && !strcmp(argv[2],"--cutefish");
    CHECK((argc==2 || probe || cutefish) && sscanf(argv[1],"%ux%u",&width,&height)==2);
    CHECK(width>=1 && width<=1920 && height>=1 && height<=1080);
    display=wl_display_connect(NULL);
    struct wl_display *d=display;
    CHECK(d);
    struct wl_registry *r=wl_display_get_registry(d);
    wl_registry_add_listener(r,&registry_events,NULL);
    CHECK(wl_display_roundtrip(d)>=0);
    CHECK(capture && output && seat && keyboards && pointers && shm);
    // Preflight the exact output size and wl_shm capture before publishing
    // the socket. A GPU compositor may advertise DMA-BUF yet reject readback.
    if (probe) {
        memory=memfd_create("luminux-probe",MFD_CLOEXEC);
        CHECK(memory>=0 && ftruncate(memory,width*height*4)==0);
        Frame *f=zwlr_screencopy_manager_v1_capture_output(capture,1,output);
        CHECK(f && zwlr_screencopy_frame_v1_add_listener(f,&callbacks,NULL)==0);
        for (;;) CHECK(wl_display_dispatch(d)>=0);
    }
    if (linux_dma) zwp_linux_dmabuf_v1_add_listener(linux_dma,&dma_events,NULL);
    pointer=zwlr_virtual_pointer_manager_v1_create_virtual_pointer(pointers,seat);
    keyboard=zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(keyboards,seat);
    init_keyboard();
    CHECK(wl_display_roundtrip(d)>=0);
    int s=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0);
    struct sockaddr_un addr={.sun_family=AF_UNIX,.sun_path="/tmp/screen"};
    CHECK(s>=0 && bind(s,(struct sockaddr *)&addr,sizeof(addr))==0 && listen(s,1)==0);
    client=accept4(s,NULL,NULL,SOCK_CLOEXEC);
    close(s);
    CHECK(client>=0);
    char control[CMSG_SPACE(sizeof(int))]={0},tag;
    struct iovec vec={&tag,1};
    struct msghdr msg={.msg_iov=&vec,.msg_iovlen=1,.msg_control=control,.msg_controllen=sizeof(control)};
    CHECK(recvmsg(client,&msg,MSG_CMSG_CLOEXEC)==1 && tag=='W');
    struct cmsghdr *c=CMSG_FIRSTHDR(&msg);
    CHECK(c && c->cmsg_type==SCM_RIGHTS && c->cmsg_len==CMSG_LEN(sizeof(int)));
    memcpy(&memory,CMSG_DATA(c),sizeof(int));
#ifdef LUMINUX_COMPARE_WLR_SHM
    pair_view=map_pair(memory);
#endif
    struct pollfd fds[]={{wl_display_get_fd(d),POLLIN,0},{client,POLLIN,0},{-1,POLLIN,0}};
    for(;;) {
        CHECK(wl_display_dispatch_pending(d)>=0);
        // Do allocation round trips outside dispatch callbacks. Steady-state
        // frames only queue the capture, without an extra format round trip.
        if (queued) {
            queued=0;
            capture_next();
        }
        fds[2].fd=shell_fd;
        CHECK(wait_events(d,fds));
        if(fds[0].revents&POLLIN) CHECK(wl_display_dispatch(d)>=0);
        if(shell_fd>=0 && fds[2].revents) cutefish_event(fds[2].revents);
        if(fds[1].revents&POLLIN) input();
        else if(fds[1].revents&(POLLHUP|POLLERR|POLLNVAL)) return 0;
        // Continuous motion or display events must not postpone recovery.
        service_direct_timeout();
    }
}
