// SPDX-License-Identifier: GPL-3.0-or-later
// Submit the same kind of RGBA window the Cutefish toolkit uses without
// mapping a toplevel or changing focus. Check pixels across the process
// boundary. A readback here would synchronize the client before every swap.
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <stdio.h>
#include <string.h>
#include <wayland-client.h>
#include <wayland-egl.h>
#include "luminux-frame-check-client-protocol.h"

static struct wl_compositor *compositor;
static struct luminux_frame_check_v1 *check;
static uint32_t frame_status;

static void result(void *data, struct luminux_frame_check_v1 *proxy, uint32_t status)
{
    frame_status = status;
}

static const char *rejection(uint32_t status)
{
    switch (status) {
    case LUMINUX_FRAME_CHECK_V1_STATUS_FORMAT: return "unsupported format";
    case LUMINUX_FRAME_CHECK_V1_STATUS_GEOMETRY: return "unexpected size or stride";
    case LUMINUX_FRAME_CHECK_V1_STATUS_CLEAR: return "clear frame";
    case LUMINUX_FRAME_CHECK_V1_STATUS_ALPHA: return "missing or incorrect alpha";
    case LUMINUX_FRAME_CHECK_V1_STATUS_COLOR: return "color mismatch";
    default: return "probe buffer unavailable";
    }
}

static const struct luminux_frame_check_v1_listener response = {result};

static void bind_global(void *data, struct wl_registry *registry, uint32_t name,
                        const char *interface, uint32_t version)
{
    if (!compositor && !strcmp(interface, "wl_compositor") && version)
        compositor = wl_registry_bind(registry, name, &wl_compositor_interface, 1);
    if (!check && !strcmp(interface, "luminux_frame_check_v1") && version) {
        check = wl_registry_bind(registry, name, &luminux_frame_check_v1_interface, 1);
        if (check) luminux_frame_check_v1_add_listener(check, &response, NULL);
    }
}

static void removed(void *data, struct wl_registry *registry, uint32_t name) {}
static const struct wl_registry_listener listener = {bind_global, removed};

static GLuint shader(GLenum type, const char *source)
{
    GLuint id = glCreateShader(type);
    glShaderSource(id, 1, &source, NULL);
    glCompileShader(id);
    return id;
}

int main(int argc, char **argv)
{
    // Negative controls used in CI. They can only make a probe fail.
    int blank = -1;
    if (argc == 2 && !strcmp(argv[1], "--blank-first")) blank = 0;
    else if (argc == 2 && !strcmp(argv[1], "--blank-second")) blank = 1;
    else if (argc != 1) return 1;
    struct wl_display *wl = wl_display_connect(NULL);
    if (!wl) return 1;
    struct wl_registry *registry = wl_display_get_registry(wl);
    if (!registry || wl_registry_add_listener(registry, &listener, NULL) ||
        wl_display_roundtrip(wl) < 0 || !compositor || !check) return 2;
    struct wl_surface *surface = wl_compositor_create_surface(compositor);
    if (!surface) return 3;
    enum { width = 760, height = 450 };
    struct wl_egl_window *window = wl_egl_window_create(surface, width, height);
    EGLDisplay display = eglGetPlatformDisplay(EGL_PLATFORM_WAYLAND_KHR, wl, NULL);
    if (!window || display == EGL_NO_DISPLAY || !eglInitialize(display, NULL, NULL)) return 4;
    const EGLint attrs[] = {EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RENDERABLE_TYPE,
        EGL_OPENGL_ES3_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8,
        EGL_ALPHA_SIZE, 8, EGL_STENCIL_SIZE, 8, EGL_NONE};
    EGLint count;
    EGLConfig config;
    if (!eglChooseConfig(display, attrs, &config, 1, &count) || count != 1) return 5;
    const EGLint es[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
    EGLContext context = eglCreateContext(display, config, EGL_NO_CONTEXT, es);
    EGLSurface target = eglCreateWindowSurface(display, config, (EGLNativeWindowType)window, NULL);
    if (context == EGL_NO_CONTEXT || target == EGL_NO_SURFACE ||
        !eglMakeCurrent(display, target, target, context) || !eglSwapInterval(display, 0)) return 6;
    typedef const char *(*DriverName)(EGLDisplay);
    DriverName driver = (DriverName)
        eglGetProcAddress("eglGetDisplayDriverName");
    const char *name = driver ? driver(display) : NULL;
    fprintf(stderr, "Cutefish EGL window driver: %.40s\n", name ? name : "unknown");
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    if (!renderer) return 7;
    fprintf(stderr, "Cutefish client GL renderer: %.150s\n", renderer);
    int hardware = (!name || !strcmp(name,"zink")) && strcasestr(renderer, "zink") != NULL;
    const char *software[] = { "llvmpipe", "lavapipe", "swiftshader", "softpipe", "swrast", "software", NULL };
    for (int i = 0; software[i]; ++i)
        if (strcasestr(renderer, software[i])) hardware = 0;
    // Record a non-hardware context even if its later swap fails. Only
    // announce a hardware pass after both committed frames match.
    if (!hardware) {
        puts("unverified");
        fflush(stdout);
    }

    // Exercise texture sampling, alpha and two independent back buffers.
    GLuint program = glCreateProgram();
    GLuint vs = shader(GL_VERTEX_SHADER,
        "#version 300 es\nout vec2 uv; void main(){"
        "uv=vec2((gl_VertexID<<1)&2, gl_VertexID&2); gl_Position=vec4(uv*2.-1.,0.,1.);}");
    GLuint fs = shader(GL_FRAGMENT_SHADER,
        "#version 300 es\nprecision highp float; in vec2 uv; uniform sampler2D src;"
        "out vec4 color; void main(){color=texture(src,uv);}");
    glAttachShader(program,vs);
    glAttachShader(program,fs);
    glLinkProgram(program);
    GLint linked = 0;
    glGetProgramiv(program, GL_LINK_STATUS, &linked);
    if (!linked) return 8;
    glUseProgram(program);
    GLuint texture;
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    const GLubyte colors[2][16] = {
        {255,0,0,255, 0,128,0,128, 0,0,255,255, 255,255,0,255},
        {0,128,0,128, 255,0,0,255, 255,255,0,255, 0,0,255,255}
    };
    const GLenum back = GL_BACK;
    glDrawBuffers(1, &back);
    glViewport(0,0,width,height);
    for (int phase = 0; phase < 2; ++phase) {
        glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,2,2,0,GL_RGBA,GL_UNSIGNED_BYTE,colors[phase]);
        if (phase == blank) {
            glClearColor(0,0,0,0);
            glClear(GL_COLOR_BUFFER_BIT);
        } else {
            glDrawArrays(GL_TRIANGLES,0,3);
        }
        if (glGetError() || !eglSwapBuffers(display,target)) return 9;
        frame_status = LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
        luminux_frame_check_v1_verify(check, surface, phase);
        if (wl_display_roundtrip(wl) < 0)
            frame_status = LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
        if (frame_status != LUMINUX_FRAME_CHECK_V1_STATUS_MATCHED) {
            fprintf(stderr, "Cutefish rejected EGL frame %d after swap (%s)\n",
                    phase + 1, rejection(frame_status));
            return 10;
        }
    }
    glDeleteTextures(1,&texture);
    glDeleteShader(vs);
    glDeleteShader(fs);
    glDeleteProgram(program);
    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    eglDestroySurface(display, target);
    eglDestroyContext(display, context);
    eglTerminate(display);
    wl_egl_window_destroy(window);
    wl_surface_destroy(surface);
    luminux_frame_check_v1_destroy(check);
    wl_compositor_destroy(compositor);
    wl_registry_destroy(registry);
    wl_display_disconnect(wl);
    if (hardware) puts("zink");
    return 0;
}
