// SPDX-License-Identifier: GPL-3.0-or-later
// One fullscreen surface on Luminux's private labwc. The inner compositor
// keeps its own Wayland clients, application focus, shell and cursor.
#include "core/luminux_host.h"
#include "input/input_manager.h"
#include <wayland-client.h>
#include "luminux-xdg.h"
#include "luminux-viewporter.h"
#include <GLES2/gl2.h>
#include <sys/mman.h>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>
#include <linux/input-event-codes.h>
#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <vector>

namespace luminux {
namespace {
using Clock = std::chrono::steady_clock;
struct Image {
    wl_buffer *buffer{};
    unsigned char *data{};
    bool held{};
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
    Image images[2];
    std::vector<unsigned char> pixels;
    std::set<uint32_t> keys, buttons;
    bool configured{}, refresh{true}, synthShift{};
} host;

[[noreturn]] void fail(const char *stage) {
    std::fprintf(stderr, "Luminux nested Cutefish output stopped at %s\n",stage);
    std::_Exit(1);
}

void releaseKeys() {
    for (auto code : host.keys) host.input->onKey(Clock::now(),code,false);
    host.keys.clear();
    if (host.synthShift) host.input->onKey(Clock::now(),KEY_LEFTSHIFT,false);
    host.synthShift=false;
}

void releaseButtons() {
    for (auto button : host.buttons) host.input->onPointerButton(Clock::now(),button,false);
    host.buttons.clear();
}

void move(wl_fixed_t x, wl_fixed_t y) {
    const float px=wl_fixed_to_double(x)*host.width/host.availableWidth;
    const float py=wl_fixed_to_double(y)*host.height/host.availableHeight;
    host.input->onPointerMotionLogical(Clock::now(),{px,py});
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
        if (down ? host.buttons.insert(code).second : host.buttons.erase(code)!=0)
            host.input->onPointerButton(Clock::now(),code,down);
    },
    .axis=[](void *, wl_pointer *, uint32_t, uint32_t axis, wl_fixed_t amount) {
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
            host.compositor=static_cast<wl_compositor *>(bind(wl_compositor_interface,3));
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

void pollHost() {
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
}
bool needsFrame() { return host.refresh; }
void present(int width,int height) {
    if (width!=host.width || height!=host.height) fail("geometry");
    host.refresh=true;
    if (!host.configured) return;
    for (auto &image:host.images) {
        if (image.held) continue;
        // Attribute readback errors to this operation, not an earlier draw.
        for (GLenum error=glGetError();error!=GL_NO_ERROR;error=glGetError()) {
            static bool logged=false;
            if (!logged) std::fprintf(stderr,"Luminux Cutefish scene GL error %#x\n",error);
            logged=true;
        }
        glPixelStorei(GL_PACK_ALIGNMENT,4);
        glReadPixels(0,0,width,height,GL_RGBA,GL_UNSIGNED_BYTE,host.pixels.data());
        if (glGetError()!=GL_NO_ERROR) fail("pixel readback");
        // GL's origin is bottom left. XRGB is stored as B,G,R,X on ARM64.
        for (int y=0;y<height;++y) {
            auto *dst=image.data+4*width*y;
            const auto *src=host.pixels.data()+4*width*(height-1-y);
            for (int i=0;i<4*width;i+=4) {
                dst[i]=src[i+2]; dst[i+1]=src[i+1]; dst[i+2]=src[i]; dst[i+3]=255;
            }
        }
        image.held=true;
        wl_surface_attach(host.surface,image.buffer,0,0);
        wl_surface_damage(host.surface,0,0,INT32_MAX,INT32_MAX);
        wl_surface_commit(host.surface);
        if (wl_display_flush(host.display)<0 && errno!=EAGAIN) fail("submit");
        static bool submitted=false;
        if (!submitted) {
            const int fd=open("/tmp/cutefish.frame",O_CREAT|O_EXCL|O_CLOEXEC|O_WRONLY,0600);
            if (fd<0) fail("first frame marker");
            close(fd);
            submitted=true;
        }
        host.refresh=false;
        return;
    }
}
} // namespace luminux
