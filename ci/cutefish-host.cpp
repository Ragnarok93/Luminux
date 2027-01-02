// SPDX-License-Identifier: GPL-3.0-or-later
// One fullscreen surface on Luminux's private labwc. The inner compositor
// keeps its own Wayland clients, application focus, shell and cursor.
#include "core/luminux_host.h"
#include "core/cutefish-direct.h"
#include "compositor/surface.h"
#include "input/input_manager.h"
#include "input/seat.h"
#include "input/session_gate.h"
#include "scene/surface_node.h"
#include "shell/controlcenter/luminux_request.h"
#include "wayland/protocols/input_method.h"
#include "wayland/protocols/text_input.h"
#include <wayland-client.h>
#include "luminux-xdg.h"
#include "luminux-viewporter.h"
#include <GLES3/gl3.h>
#include <sys/mman.h>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>
#include <linux/input-event-codes.h>
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <optional>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <vector>
#include <string>
#include <cctype>
#include <arm_neon.h>

namespace luminux {
namespace {
using Clock = std::chrono::steady_clock;
struct Box {
    int x=0, y=0, w=0, h=0;
    bool empty() const { return w<=0 || h<=0; }
    void add(Box b) {
        if (b.empty()) return;
        if (empty()) { *this=b; return; }
        const int right=std::max(x+w,b.x+b.w), bottom=std::max(y+h,b.y+b.h);
        x=std::min(x,b.x); y=std::min(y,b.y);
        w=right-x; h=bottom-y;
    }
};
struct Image {
    Box repair;
    wl_buffer *buffer{};
    unsigned char *data{};
    bool held{};
};

// Private GPU storage. Nothing in flight refers to a writable Android
// mapping until both its GL fence and the matching reader credit are ready.
struct Readback {
    GLuint buffer{};
    GLsync fence{};
    Box repair, delta;
    Clock::time_point submitted{};
    long long drawUs{}, observedUs{};
    unsigned slot{};
    bool ready{}, late{};
};

struct Tap {
    float x, y;
    Clock::time_point down;
    std::optional<Clock::time_point> released;
};

struct Host {
    cutefish::input::InputManager *input{};
    wl_display *display{};
    wl_compositor *compositor{};
    wl_shm *shm{};
    wl_seat *seat{};
    wl_pointer *pointer{};
    wl_keyboard *keyboard{};
    wl_surface *surface{};
    wp_viewporter *viewporter{};
    wp_viewport *viewport{};
    xdg_wm_base *shell{};
    xdg_surface *window{};
    xdg_toplevel *toplevel{};
    int width{}, height{}, availableWidth{}, availableHeight{}, pendingWidth{}, pendingHeight{};
    Image images[2], slots[2];
    DirectFrames direct;
    Readback queue[2];
    unsigned first=0, count=0;
    bool retired=false;
    enum { Sync, Pbo, Fallback } mode=Sync;
    Clock::time_point retryPbo=Clock::time_point::max();
    unsigned retrySeconds=1;
    unsigned long long submitted=0, enqueueUs=0, fenceUs=0, coalesced=0;
    Clock::time_point drawStart{};
    unsigned long long samples=0, drawUs=0, readUs=0, deferred=0;
    Box pending;
    bool reconfigure=true;
    std::string renderer;
    unsigned long long frames=0, partial=0, pixelsRead=0;
    Clock::time_point reportTime{};
    int lastRate=0;
    std::vector<unsigned char> pixels;
    std::set<uint32_t> keys, buttons;
    std::optional<Tap> tap;
    bool configured{}, refresh{true}, synthShift{};
} host;

[[noreturn]] void fail(const char *stage) {
    std::fprintf(stderr, "Luminux nested Cutefish output stopped at %s\n",stage);
    std::_Exit(1);
}

void releaseKeys() {
    host.tap.reset();
    for (auto code : host.keys) host.input->onKey(Clock::now(),code,false);
    host.keys.clear();
    if (host.synthShift) host.input->onKey(Clock::now(),KEY_LEFTSHIFT,false);
    host.synthShift=false;
}

void releaseButtons() {
    host.tap.reset();
    for (auto button : host.buttons) host.input->onPointerButton(Clock::now(),button,false);
    host.buttons.clear();
}

void move(wl_fixed_t x, wl_fixed_t y) {
    const float px=wl_fixed_to_double(x)*host.width/host.availableWidth;
    const float py=wl_fixed_to_double(y)*host.height/host.availableHeight;
    if (host.tap && (std::abs(px-host.tap->x)>8 || std::abs(py-host.tap->y)>8))
        host.tap.reset();
    host.input->onPointerMotionLogical(Clock::now(),{px,py});
}

// The nested shell draws its own cursor. Android cannot recover the shape
// from its frames. Resolve it at the inner seat after the app processes the
// click, including native shell fields and wp_cursor_shape_v1 clients.
void checkTextTap(cutefish::wayland::InputMethodManager *ime) {
    if (!host.tap || !host.tap->released) return;
    const auto elapsed=Clock::now()-*host.tap->released;
    if (elapsed>std::chrono::milliseconds(550)) { host.tap.reset(); return; }
    if (elapsed<std::chrono::milliseconds(90)) return;

    auto *seat=host.input->seat();
    if (!seat || seat->cursorHiddenByTouch() ||
        (seat->sessionGate() && seat->sessionGate()->restrictsInput())) return;
    using Shape=cutefish::input::CursorShape;
    const auto shape=seat->cursorOverride().value_or(seat->clientCursorShape().value_or(
        seat->hasClientCursorRequest() ? Shape::Hidden : seat->compositorCursorShape()));
    bool editable=shape==Shape::Text || shape==Shape::VerticalText;

    // Some toolkits supply bitmap cursors. Use the active text-input-v1/v3
    // caret only on the clicked surface and line. A focused address bar
    // alone must not open the keyboard for a tap on another tab or button.
    if (!editable && ime && ime->hasFocusedTextInput() &&
        seat->pointerFocus() && seat->focusedSurface()) {
        auto *surface=seat->pointerFocus();
        while (surface && surface!=seat->focusedSurface()) surface=surface->parentSurface();
        const auto *active=ime->relay()->active();
        if (surface && surface->node() && active && active->state().rectangle) {
            const auto &rect=*active->state().rectangle;
            const auto pos=surface->node()->absolutePosition();
            const float distance=host.tap->y-pos.y()-rect.y();
            editable=rect.height()>0 && rect.height()<=128 &&
                     distance>=-5 && distance<=rect.height()+5;
        }
    }
    if (!editable) return;
    host.tap.reset();
    luminux_android::requestMarker("/tmp/cutefish-ime.request");
}

const wl_pointer_listener pointerEvents{
    .enter=[](void *, wl_pointer *p, uint32_t serial, wl_surface *, wl_fixed_t x, wl_fixed_t y) {
        wl_pointer_set_cursor(p,serial,nullptr,0,0);
        move(x,y);
    },
    .leave=[](void *, wl_pointer *, uint32_t, wl_surface *) { releaseButtons(); },
    .motion=[](void *, wl_pointer *, uint32_t, wl_fixed_t x, wl_fixed_t y) { move(x,y); },
    .button=[](void *, wl_pointer *, uint32_t, uint32_t, uint32_t code, uint32_t state) {
        const bool down=state==WL_POINTER_BUTTON_STATE_PRESSED;
        if (!(down ? host.buttons.insert(code).second : host.buttons.erase(code)!=0)) return;
        const auto now=Clock::now();
        if (code!=BTN_LEFT || host.buttons.size()>1) host.tap.reset();
        else if (down) {
            const auto pos=host.input->pointerPosition();
            host.tap=Tap{static_cast<float>(pos.x()),static_cast<float>(pos.y()),now,{}};
        } else if (host.tap && now-host.tap->down<std::chrono::milliseconds(600))
            host.tap->released=now;
        else host.tap.reset();
        host.input->onPointerButton(now,code,down);
    },
    .axis=[](void *, wl_pointer *, uint32_t, uint32_t axis, wl_fixed_t amount) {
        host.tap.reset();
        const float v=wl_fixed_to_double(amount);
        host.input->onPointerAxis(Clock::now(),{axis ? v : 0.f, axis ? 0.f : v},false);
    },
    .frame=[](void *, wl_pointer *) {},
    .axis_source=[](void *, wl_pointer *, uint32_t) {},
    .axis_stop=[](void *, wl_pointer *, uint32_t, uint32_t) { host.input->onPointerAxisStop(Clock::now()); },
    .axis_discrete=[](void *, wl_pointer *, uint32_t, int32_t) {}
};

const wl_keyboard_listener keyboardEvents{
    .keymap=[](void *, wl_keyboard *, uint32_t, int32_t fd, uint32_t) { close(fd); },
    .enter=[](void *, wl_keyboard *, uint32_t, wl_surface *, wl_array *) {},
    .leave=[](void *, wl_keyboard *, uint32_t, wl_surface *) { releaseKeys(); },
    .key=[](void *, wl_keyboard *, uint32_t, uint32_t, uint32_t key, uint32_t state) {
        host.tap.reset();
        const bool down=state==WL_KEYBOARD_KEY_STATE_PRESSED;
        if (down ? host.keys.insert(key).second : host.keys.erase(key)!=0)
            host.input->onKey(Clock::now(),key,down);
    },
    .modifiers=[](void *, wl_keyboard *, uint32_t, uint32_t depressed, uint32_t, uint32_t, uint32_t) {
        // The outer virtual keyboard uses the standard evdev map and
        // emits a modifier-only Shift for text supplied by the Android IME.
        if (host.keys.count(KEY_LEFTSHIFT) || host.keys.count(KEY_RIGHTSHIFT)) return;
        const bool shifted=depressed & 1;
        if (shifted!=host.synthShift) {
            host.input->onKey(Clock::now(),KEY_LEFTSHIFT,shifted);
            host.synthShift=shifted;
        }
    },
    .repeat_info=[](void *, wl_keyboard *, int32_t, int32_t) {}
};

const wl_seat_listener seatEvents{
    .capabilities=[](void *, wl_seat *seat, uint32_t caps) {
        if ((caps & WL_SEAT_CAPABILITY_POINTER) && !host.pointer) {
            host.pointer=wl_seat_get_pointer(seat);
            wl_pointer_add_listener(host.pointer,&pointerEvents,nullptr);
        } else if (!(caps & WL_SEAT_CAPABILITY_POINTER) && host.pointer) {
            releaseButtons();
            wl_pointer_release(host.pointer);
            host.pointer=nullptr;
        }
        if ((caps & WL_SEAT_CAPABILITY_KEYBOARD) && !host.keyboard) {
            host.keyboard=wl_seat_get_keyboard(seat);
            wl_keyboard_add_listener(host.keyboard,&keyboardEvents,nullptr);
        } else if (!(caps & WL_SEAT_CAPABILITY_KEYBOARD) && host.keyboard) {
            releaseKeys();
            wl_keyboard_release(host.keyboard);
            host.keyboard=nullptr;
        }
    },
    .name=[](void *, wl_seat *, const char *) {}
};
const xdg_wm_base_listener shellEvents{
    .ping=[](void *, xdg_wm_base *base, uint32_t serial) { xdg_wm_base_pong(base,serial); }
};
const wl_registry_listener globals{
    .global=[](void *, wl_registry *registry, uint32_t name, const char *interface, uint32_t version) {
        auto bind=[&](const wl_interface &type,uint32_t v) {
            return wl_registry_bind(registry,name,&type,v);
        };
        if (!std::strcmp(interface,"wl_compositor") && version>=3)
            host.compositor=static_cast<wl_compositor *>(bind(wl_compositor_interface,std::min(version,4u)));
        else if (!std::strcmp(interface,"wl_shm"))
            host.shm=static_cast<wl_shm *>(bind(wl_shm_interface,1));
        else if (!std::strcmp(interface,"wp_viewporter"))
            host.viewporter=static_cast<wp_viewporter *>(bind(wp_viewporter_interface,1));
        else if (!std::strcmp(interface,"xdg_wm_base")) {
            host.shell=static_cast<xdg_wm_base *>(bind(xdg_wm_base_interface,1));
            xdg_wm_base_add_listener(host.shell,&shellEvents,nullptr);
        } else if (!std::strcmp(interface,"wl_seat") && version>=5 && !host.seat) {
            host.seat=static_cast<wl_seat *>(bind(wl_seat_interface,5));
            wl_seat_add_listener(host.seat,&seatEvents,nullptr);
        }
    },
    .global_remove=[](void *, wl_registry *, uint32_t) {}
};
const xdg_surface_listener windowEvents{
    .configure=[](void *, xdg_surface *surface,uint32_t serial) {
        xdg_surface_ack_configure(surface,serial);
        if (host.pendingWidth>0 && host.pendingHeight>0) {
            host.availableWidth=host.pendingWidth;
            host.availableHeight=host.pendingHeight;
        }
        wp_viewport_set_destination(host.viewport,host.availableWidth,host.availableHeight);
        host.reconfigure=true;
        host.configured=true;
        host.refresh=true;
    }
};
const xdg_toplevel_listener topEvents{
    .configure=[](void *,xdg_toplevel *,int32_t w,int32_t h,wl_array *) {
        host.pendingWidth=w;
        host.pendingHeight=h;
    },
    .close=[](void *,xdg_toplevel *) { fail("parent window close"); }
};
const wl_buffer_listener releases{
    .release=[](void *data,wl_buffer *) { static_cast<Image *>(data)->held=false; }
};
}

bool connectHost(cutefish::input::InputManager *input,int width,int height) {
    const char *parent=std::getenv("LUMINUX_PARENT_DISPLAY");
    if (!parent || !*parent || width<1 || height<1 || width>1920 || height>1080) return false;
    host.input=input;
    host.width=host.availableWidth=width;
    host.height=host.availableHeight=height;
    host.display=wl_display_connect(parent);
    if (!host.display) return false;
    auto *registry=wl_display_get_registry(host.display);
    wl_registry_add_listener(registry,&globals,nullptr);
    if (wl_display_roundtrip(host.display)<0 || !host.seat || !host.compositor ||
            !host.viewporter || !host.shm || !host.shell) return false;
    wl_registry_destroy(registry);
    host.surface=wl_compositor_create_surface(host.compositor);
    host.viewport=wp_viewporter_get_viewport(host.viewporter,host.surface);
    host.window=xdg_wm_base_get_xdg_surface(host.shell,host.surface);
    xdg_surface_add_listener(host.window,&windowEvents,nullptr);
    host.toplevel=xdg_surface_get_toplevel(host.window);
    xdg_toplevel_add_listener(host.toplevel,&topEvents,nullptr);
    xdg_toplevel_set_title(host.toplevel,"Cutefish");
    xdg_toplevel_set_app_id(host.toplevel,"app.luminux.cutefish");
    xdg_toplevel_set_fullscreen(host.toplevel,nullptr);
    const int bytes=width*height*4;
    host.pixels.resize(bytes);
    for (auto &image:host.images) {
        image.repair={0,0,width,height};
        int fd=memfd_create("luminux-cutefish",MFD_CLOEXEC);
        if (fd<0) return false;
        if (ftruncate(fd,bytes)!=0) { close(fd); return false; }
        auto *ptr=mmap(nullptr,bytes,PROT_WRITE|PROT_READ,MAP_SHARED,fd,0);
        if (ptr==MAP_FAILED) { close(fd); return false; }
        image.data=static_cast<unsigned char *>(ptr);
        auto *pool=wl_shm_create_pool(host.shm,fd,bytes);
        close(fd);
        image.buffer=wl_shm_pool_create_buffer(pool,0,width,height,width*4,WL_SHM_FORMAT_XRGB8888);
        wl_shm_pool_destroy(pool);
        wl_buffer_add_listener(image.buffer,&releases,&image);
    }
    wl_surface_commit(host.surface);
    return wl_display_roundtrip(host.display)>=0;
}

// Output totals remain cumulative. Time samples have different meanings
// for a mapped PBO, synchronous readback and the parent viewport.
static void resetTimings() {
    host.submitted=host.enqueueUs=host.fenceUs=host.coalesced=0;
    host.samples=host.drawUs=host.readUs=host.deferred=0;
    host.lastRate=0;
}

void pollHost(cutefish::wayland::InputMethodManager *ime) {
    while (wl_display_prepare_read(host.display)<0)
        if (wl_display_dispatch_pending(host.display)<0) fail("dispatch");
    if (wl_display_flush(host.display)<0 && errno!=EAGAIN) fail("flush");
    pollfd p{wl_display_get_fd(host.display),POLLIN,0};
    const int n=poll(&p,1,0);
    if (n<0 && errno!=EINTR) fail("poll");
    if (n>0) {
        if (wl_display_read_events(host.display)<0 || wl_display_dispatch_pending(host.display)<0)
            fail("parent disconnected");
    } else wl_display_cancel_read(host.display);
    checkTextTap(ime);
    const bool active=host.direct.active();
    host.direct.update(host.availableWidth!=host.width || host.availableHeight!=host.height);
    if (active!=host.direct.active()) resetTimings();
    if (active!=host.direct.active() || host.direct.resumeParent() || host.direct.forceRedraw()) {
        host.refresh=host.reconfigure=true;
    }
}
static bool canStage() {
    // Keep the pipeline full if a fence missed a tick. After retiring
    // an image, the next credit cannot be polled until the next tick.
    // If the reader stays stalled, don't start a second speculative copy.
    return host.count==0 || (host.count==1 && (host.direct.slot()>=0 || host.retired));
}

bool needsFrame() {
    if (!host.refresh || !host.direct.active() || host.direct.resumeParent()) return host.refresh;
    return host.mode==Host::Pbo ? canStage() : host.direct.slot()>=0;
}

void beginDraw() {
    if (host.direct.active()) host.drawStart=Clock::now();
}

bool checkRenderer() {
    auto *value=reinterpret_cast<const char *>(glGetString(GL_RENDERER));
    if (!value || !*value) return false;
    host.renderer=value;
    std::string name=host.renderer;
    for (char &ch:name) ch=std::tolower(static_cast<unsigned char>(ch));
    const char *requested=std::getenv("LUMINUX_REQUIRE_ZINK");
    if (requested && !std::strcmp(requested,"1")) {
        if (name.find("zink")==std::string::npos) return false;
        for (const char *sw:{"llvmpipe","lavapipe","softpipe","swiftshader","swrast","software"})
            if (name.find(sw)!=std::string::npos) return false;
    }
    // The compositor requests ES2. Mesa may actually return an ES3
    // context. Never issue ES3 calls based on the requested version.
    const char *test=std::getenv("LUMINUX_TEST_PBO");
    if ((requested && !std::strcmp(requested,"1")) || (test && !std::strcmp(test,"1"))) {
        const auto *version=reinterpret_cast<const char *>(glGetString(GL_VERSION));
        host.mode=version && std::strncmp(version,"OpenGL ES 3.",12)==0 ? Host::Pbo : Host::Fallback;
    }
    if (host.renderer.size()>150) host.renderer.resize(150);
    for (char &ch:host.renderer) if (ch<' ' || ch>'~') ch=' ';
    return true;
}

// Only app-owned session paths, never follow a link or overwrite its target.
static bool publish(const char *name, const char *value) {
    const std::string tmp=std::string(name)+".new";
    int fd=open(tmp.c_str(),O_CREAT|O_EXCL|O_CLOEXEC|O_WRONLY,0600);
    if (fd<0) return false;
    const ssize_t bytes=static_cast<ssize_t>(std::strlen(value));
    const bool ok=write(fd,value,bytes)==bytes;
    if (close(fd)==0 && ok && rename(tmp.c_str(),name)==0) return true;
    unlink(tmp.c_str());
    return false;
}

static void report(int rate) {
    const auto now=Clock::now();
    if (rate==host.lastRate && now-host.reportTime<std::chrono::seconds(1)) return;
    host.reportTime=now;
    host.lastRate=rate;
    char sample[281];
    std::snprintf(sample,sizeof(sample),"%d\n%llu\n%llu\n%llu\n%llu\n%llu\n%llu\n%llu\n%llu\n%d\n%llu\n%llu\n%llu\n%llu\n",
                  rate,host.frames,host.partial,host.pixelsRead,host.frames*host.width*host.height,
                  host.samples,host.drawUs,host.readUs,host.deferred,
                  host.direct.active() && !host.direct.resumeParent() ? int(host.mode) : 0,
                  host.submitted,host.enqueueUs,host.fenceUs,host.coalesced);
    publish("/tmp/cutefish.stats",sample);
}

static void convertPixels(unsigned char *data, Box rect, const unsigned char *pixels) {
    // Convert only the stale area of this free buffer. Reverse GL row
    // order and swizzle RGBA to little-endian XRGB in one pass.
    for (int row=0;row<rect.h;++row) {
        auto *dst=data+4*(host.width*(rect.y+row)+rect.x);
        const auto *src=pixels+4*rect.w*(rect.h-1-row);
        int i=0;
        for (;i+16<=rect.w;i+=16) {
            auto rgba=vld4q_u8(src+4*i);
            std::swap(rgba.val[0],rgba.val[2]);
            rgba.val[3]=vdupq_n_u8(255);
            vst4q_u8(dst+4*i,rgba);
        }
        for (;i<rect.w;++i) {
            dst[4*i]=src[4*i+2]; dst[4*i+1]=src[4*i+1];
            dst[4*i+2]=src[4*i]; dst[4*i+3]=255;
        }
    }
}

static GLenum readError() {
    const GLenum error=glGetError();
    if (error==0x0507 /* GL_CONTEXT_LOST */) {
        std::fputs("Cutefish lost the compositor GL context\n",stderr);
        std::_Exit(92);
    }
    return error;
}

static void checkSceneErrors() {
    for (int i=0;i<16;++i) {
        const auto error=readError();
        if (error==GL_NO_ERROR) break;
        std::fprintf(stderr,"Cutefish scene GL error 0x%x\n",error);
        if (i==15) fail("scene GL error");
    }
}

static void readPixels(Image &image, Box rect) {
    checkSceneErrors();
    glPixelStorei(GL_PACK_ALIGNMENT,4);
    glReadPixels(rect.x,host.height-rect.y-rect.h,rect.w,rect.h,
                 GL_RGBA,GL_UNSIGNED_BYTE,host.pixels.data());
    if (readError()!=GL_NO_ERROR) fail("pixel readback");
    convertPixels(image.data,rect,host.pixels.data());
}

static long long micros(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now()-start).count();
}

static void invalidate() {
    const Box full{0,0,host.width,host.height};
    host.pending=full;
    for (auto &image:host.images) image.repair=full;
    for (auto &image:host.slots) image.repair=full;
    host.refresh=true;
}

void releaseReadback() {
    for (auto &job:host.queue) {
        if (job.fence) glDeleteSync(job.fence);
        if (job.buffer) glDeleteBuffers(1,&job.buffer);
        job={};
    }
    host.count=host.first=0;
}

static void fallback(const char *where) {
    std::fprintf(stderr,"Luminux Cutefish PBO %s failed, resuming synchronous readback\n",where);
    glBindBuffer(GL_PIXEL_PACK_BUFFER,0);
    releaseReadback();
    // A failed map or unmap may have partially filled an unsubmitted
    // slot. Resend a complete frame under the same credit before reuse.
    invalidate();
    resetTimings();
    host.mode=Host::Fallback;
    host.retryPbo=Clock::now()+std::chrono::seconds(host.retrySeconds);
    host.retrySeconds=std::min(60u,host.retrySeconds*2);
}

static bool sendDirect(Box delta, Box repair, long long draw, long long read) {
    if (!host.direct.submit(delta.x,delta.y,delta.w,delta.h,std::min<long long>(read,INT32_MAX))) {
        host.direct.closePeer();
        releaseReadback();
        resetTimings();
        invalidate();
        return false;
    }
    ++host.samples;
    host.drawUs+=draw;
    host.readUs+=read;
    ++host.frames;
    host.pixelsRead+=repair.w*repair.h;
    if (repair.w*repair.h<host.width*host.height) ++host.partial;
    return true;
}

// Called on the GL thread before the scene's idle check. The headless
// clock provides the poll cadence. Never wait for a GPU fence here.
void serviceReadback(int rate) {
    host.retired=false;
    if (host.mode==Host::Fallback && host.direct.active() && !host.direct.resumeParent()
        && Clock::now()>=host.retryPbo) {
        host.mode=Host::Pbo;
        resetTimings();
        invalidate();
    }
    if (host.mode!=Host::Pbo) return;
    if (!host.direct.active() || host.direct.resumeParent()) {
        if (host.queue[0].buffer) {
            releaseReadback();
            invalidate();
        }
        return;
    }
    if (!host.count) return;
    checkSceneErrors();
    auto &job=host.queue[host.first];
    if (!job.ready) {
        const auto result=glClientWaitSync(job.fence,0,0);
        // Backpressure is not a failed readback. Keep both fence and
        // credit and poll again, even if the scene has gone completely idle.
        if (result==GL_TIMEOUT_EXPIRED) {
            if (!job.late && micros(job.submitted)>=1000000) {
                job.late=true;
                std::fputs("Cutefish GPU readback pending for one second\n",stderr);
            }
            return;
        }
        if (result!=GL_ALREADY_SIGNALED && result!=GL_CONDITION_SATISFIED) {
            fallback("fence");
            return;
        }
        job.observedUs=micros(job.submitted);
        job.ready=true;
        glDeleteSync(job.fence);
        job.fence=nullptr;
    }
    if (host.direct.slot()<0) return;
    if (unsigned(host.direct.slot())!=job.slot) {
        fallback("slot");
        return;
    }
    const auto start=Clock::now();
    glBindBuffer(GL_PIXEL_PACK_BUFFER,job.buffer);
    const auto *src=static_cast<const unsigned char *>(glMapBufferRange(
            GL_PIXEL_PACK_BUFFER,0,job.repair.w*job.repair.h*4,GL_MAP_READ_BIT));
    if (!src) {
        fallback("map");
        return;
    }
    convertPixels(host.direct.data(),job.repair,src);
    const auto valid=glUnmapBuffer(GL_PIXEL_PACK_BUFFER);
    glBindBuffer(GL_PIXEL_PACK_BUFFER,0);
    if (!valid || readError()!=GL_NO_ERROR) {
        fallback("unmap");
        return;
    }
    if (!sendDirect(job.delta,job.repair,job.drawUs,micros(start))) return;
    host.retrySeconds=1;
    host.fenceUs+=job.observedUs;
    --host.count;
    host.first^=1;
    host.retired=true;
    report(rate);
}

static bool stageReadback() {
    const auto start=Clock::now();
    checkSceneErrors();
    auto &job=host.queue[(host.first+host.count)&1];
    const bool allocate=!job.buffer;
    if (allocate) glGenBuffers(1,&job.buffer);
    if (!job.buffer) return false;
    glBindBuffer(GL_PIXEL_PACK_BUFFER,job.buffer);
    if (allocate) glBufferData(GL_PIXEL_PACK_BUFFER,host.width*host.height*4,nullptr,GL_STREAM_READ);
    if (readError()!=GL_NO_ERROR) return false;
    job.slot=host.direct.nextSlot() ^ host.count;
    auto &image=host.slots[job.slot];
    const Box rect=image.repair;
    glPixelStorei(GL_PACK_ALIGNMENT,4);
    glReadPixels(rect.x,host.height-rect.y-rect.h,rect.w,rect.h,GL_RGBA,GL_UNSIGNED_BYTE,nullptr);
    glBindBuffer(GL_PIXEL_PACK_BUFFER,0);
    if (readError()!=GL_NO_ERROR) return false;
    job.fence=glFenceSync(GL_SYNC_GPU_COMMANDS_COMPLETE,0);
    if (!job.fence) return false;
    // The retained target's endFrame flushes the command stream.
    job.ready=job.late=false;
    job.submitted=Clock::now();
    job.drawUs=std::chrono::duration_cast<std::chrono::microseconds>(start-host.drawStart).count();
    job.repair=rect;
    job.delta=host.pending;
    // Start fresh histories now. More damage can arrive before retirement.
    image.repair={};
    host.pending={};
    host.refresh=false;
    ++host.count;
    ++host.submitted;
    host.enqueueUs+=micros(start);
    return true;
}

void present(int width,int height,int x,int y,int w,int h,int rate) {
    if (width!=host.width || height!=host.height) fail("geometry");
    const Box full{0,0,width,height};
    Box changed{x,y,w,h};
    if (host.reconfigure || x<0 || y<0 || w<0 || h<0 || w>width || h>height ||
        x>width-w || y>height-h) changed=full;
    host.reconfigure=false;
    // pending is the delta since the last submission. A particular buffer
    // may be older, including when both are owned by the parent compositor.
    host.pending.add(changed);
    for (auto &image:host.images) image.repair.add(changed);
    if (host.direct.active()) for (auto &image:host.slots) image.repair.add(changed);
    host.refresh=!host.pending.empty();
    if (!host.configured || !host.refresh) {
        if (host.frames) report(rate);
        return;
    }
    if (host.direct.active() && !host.direct.resumeParent()) {
        if (host.mode==Host::Pbo) {
            if (!canStage()) {
                if (!changed.empty()) {
                    ++host.coalesced;
                    if (host.direct.slot()<0) ++host.deferred;
                }
                report(rate);
                return;
            }
            if (stageReadback()) {
                report(rate);
                return;
            }
            fallback("enqueue");
        }
        if (host.direct.slot()<0) {
            if (!changed.empty()) ++host.deferred;
            report(rate);
            return;
        }
        auto &image=host.slots[host.direct.slot()];
        const Box repair=image.repair;
        image.data=host.direct.data();
        const auto draw=micros(host.drawStart);
        const auto start=Clock::now();
        readPixels(image,repair);
        if (sendDirect(host.pending,repair,draw,micros(start))) {
            image.repair={};
            host.pending={};
            host.refresh=false;
            report(rate);
            return;
        }
    }
    for (auto &image:host.images) {
        if (image.held) continue;
        const Box repair=image.repair, delta=host.pending;
        readPixels(image,repair);
        image.held=true;
        wl_surface_attach(host.surface,image.buffer,0,0);
        if (wl_surface_get_version(host.surface)>=4)
            wl_surface_damage_buffer(host.surface,delta.x,delta.y,delta.w,delta.h);
        else
            wl_surface_damage(host.surface,0,0,INT32_MAX,INT32_MAX);
        wl_surface_commit(host.surface);
        if (wl_display_flush(host.display)<0 && errno!=EAGAIN) fail("submit");
        image.repair={};
        host.pending={};
        host.refresh=false;
        ++host.frames;
        host.pixelsRead+=repair.w*repair.h;
        if (repair.w*repair.h<width*height) ++host.partial;
        if (host.direct.resumeParent()) {
            host.direct.parentCommitted();
            resetTimings();
        }
        if (host.frames==1) host.direct.offer();
        if (host.frames==1 && !publish("/tmp/cutefish.frame",(host.renderer+"\n").c_str()))
            fail("first frame marker");
        report(rate);
        return;
    }
}
} // namespace luminux
