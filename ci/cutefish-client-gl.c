// SPDX-License-Identifier: GPL-3.0-or-later
// One-shot EGL check on Cutefish's actual client socket. A roleless surface
// can submit a buffer without taking focus or creating a visible window.
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <stdio.h>
#include <string.h>
#include <wayland-client.h>
#include <wayland-egl.h>

static void bind_global(void *data, struct wl_registry *registry, uint32_t name,
                        const char *interface, uint32_t version)
{
    struct wl_compositor **compositor = data;
    if (!*compositor && !strcmp(interface, "wl_compositor") && version)
        *compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 1);
}

static void removed(void *data, struct wl_registry *registry, uint32_t name) {}
static const struct wl_registry_listener listener = {bind_global, removed};

int main(void)
{
    struct wl_display *wl = wl_display_connect(NULL);
    if (!wl) return 1;
    struct wl_registry *registry = wl_display_get_registry(wl);
    struct wl_compositor *compositor = NULL;
    if (!registry || wl_registry_add_listener(registry, &listener, &compositor) ||
        wl_display_roundtrip(wl) < 0 || !compositor) return 2;
    struct wl_surface *surface = wl_compositor_create_surface(compositor);
    if (!surface) return 3;
    struct wl_egl_window *window = wl_egl_window_create(surface, 32, 32);
    EGLDisplay display = eglGetPlatformDisplay(EGL_PLATFORM_WAYLAND_KHR, wl, NULL);
    if (!window || display == EGL_NO_DISPLAY || !eglInitialize(display, NULL, NULL)) return 4;
    const EGLint attrs[] = { EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE,
        EGL_OPENGL_ES2_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_NONE };
    EGLint count;
    EGLConfig config;
    if (!eglChooseConfig(display, attrs, &config, 1, &count) || count != 1) return 5;
    const EGLint es[] = { EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE };
    EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, es);
    EGLSurface target = eglCreateWindowSurface(display, config, (EGLNativeWindowType)window, NULL);
    if (!eglMakeCurrent(display, target, target, context) || target == EGL_NO_SURFACE) return 6;
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    if (!renderer) return 7;
    int hardware = strcasestr(renderer, "zink") != NULL;
    const char *software[] = { "llvmpipe", "lavapipe", "swiftshader", "softpipe", "swrast", "software", NULL };
    for (int i = 0; software[i]; ++i)
        if (strcasestr(renderer, software[i])) hardware = 0;
    unsigned char pixel[4] = {0};
    glClearColor(1, 0, 1, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    glReadPixels(16, 16, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    if (glGetError() || pixel[0] != 255 || pixel[1] || pixel[2] != 255) return 8;
    if (!eglSwapBuffers(display, target) || wl_display_roundtrip(wl) < 0) return 9;
    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    eglDestroySurface(display, target);
    eglDestroyContext(display, context);
    eglTerminate(display);
    wl_egl_window_destroy(window);
    wl_surface_destroy(surface);
    wl_compositor_destroy(compositor);
    wl_registry_destroy(registry);
    wl_display_disconnect(wl);
    puts(hardware ? "zink" : "unverified");
    return 0;
}
