// SPDX-License-Identifier: GPL-3.0-or-later
// Android owns the sealed wl_shm storage. Request 8 alternates two fixed
// slots, allowing Android to consume one image while we capture the next.
// Request 9 starts a stream with two credits. Android returns each slot
// explicitly (10/11). Only one screencopy may be outstanding at a time.
#define _GNU_SOURCE
#include <wayland-client.h>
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
static int streaming;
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
    capture_next();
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
    if (paired) copy_time=now_us();
    // Screencopy fills the entire destination. Damage describes what changed
    // since the last ready frame for this manager, independent of the slot.
    if(initial) zwlr_screencopy_frame_v1_copy(f,buffers[slot]);
    else zwlr_screencopy_frame_v1_copy_with_damage(f,buffers[slot]);
}
static void flags(void *data,Frame *f,uint32_t value) { flipped=value&1; }
static void ready(void *data,Frame *f,uint32_t a,uint32_t b,uint32_t c) {
    uint64_t ready_time=paired ? now_us() : 0;
    zwlr_screencopy_frame_v1_destroy(f);
    unsigned char reply=0x40 | flipped | (format==WL_SHM_FORMAT_XBGR8888 || format==WL_SHM_FORMAT_ABGR8888 ? 2:0);
    if (probe) {
        puts(dmabuf ? "dmabuf" : "shm");
        exit(0);
    }
    unsigned char packet[15+sizeof(tiles)]={reply};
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
            held|=1u<<slot;
            last_ready=ready_time;
        }
        slot^=1;
    }
    if (with_tiles) {
        unsigned rows=(height+31)/32;
        if (initial || previous!=reply || flipped || !changed || bad_damage) {
            uint64_t full=(UINT64_C(1)<<((width+31)/32))-1;
            for (unsigned i=0;i<rows;i++) tiles[i]=full;
        }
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

static void capture_next(void) {
    changed=bad_damage=flipped=0;
    memset(tiles,0,sizeof(tiles));
    Frame *f=zwlr_screencopy_manager_v1_capture_output(capture,1,output);
    CHECK(f && zwlr_screencopy_frame_v1_add_listener(f,&callbacks,NULL)==0);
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
    if(type==9) {
        CHECK(!streaming && !pending);
        reset_buffers();
        streaming=paired=dynamic=with_tiles=1;
        slot=release_slot=held=0;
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

int main(int argc,char **argv) {
    probe=argc==3 && !strcmp(argv[2],"--probe");
    CHECK((argc==2 || probe) && sscanf(argv[1],"%ux%u",&width,&height)==2);
    CHECK(width>=1 && width<=1920 && height>=1 && height<=1080);
    struct wl_display *d=wl_display_connect(NULL);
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
    struct pollfd fds[]={{wl_display_get_fd(d),POLLIN,0},{client,POLLIN,0}};
    for(;;) {
        CHECK(wl_display_dispatch_pending(d)>=0 && wl_display_flush(d)>=0);
        if(poll(fds,2,-1)<0 && errno==EINTR) continue;
        if(fds[0].revents) CHECK(wl_display_dispatch(d)>=0);
        if(fds[1].revents) input();
    }
}
