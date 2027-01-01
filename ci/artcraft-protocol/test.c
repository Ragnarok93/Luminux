// SPDX-License-Identifier: GPL-3.0-or-later
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include "../artcraft-wayland/client.c"

extern void *run_server(void *fd);
static struct wl_compositor *compositor;

static void found(void *data, struct wl_registry *registry, uint32_t id, const char *interface, uint32_t version)
{
    if (!strcmp(interface, "wl_compositor"))
        compositor = wl_registry_bind(registry, id, &wl_compositor_interface, 1);
}
static void gone(void *data, struct wl_registry *registry, uint32_t id) {}

static double millis(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return 1000.0 * t.tv_sec + t.tv_nsec / 1e6;
}

int main(void)
{
    int fds[2], control[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, fds) == 0 && pipe(control) == 0);
    // Exercise backpressure even on systems with generous default buffers.
    int budget = 4096;
    assert(setsockopt(fds[1], SOL_SOCKET, SO_SNDBUF, &budget, sizeof(budget)) == 0);
    pthread_t server;
    assert(pthread_create(&server, NULL, run_server, &fds[0]) == 0);
    struct wl_display *display = wl_display_connect_to_fd(fds[1]);
    assert(display);
    struct wl_registry *registry = wl_display_get_registry(display);
    const struct wl_registry_listener callbacks = {found, gone};
    wl_registry_add_listener(registry, &callbacks, NULL);
    assert(wl_display_roundtrip(display) >= 0 && compositor);

    struct wl_surface *windows[2];
    struct connection *clients[2];
    struct row rows[4096] = {
        {"File", "", 0, 2, 0, 1},
        {"Open", "o", 1, 0, 0, 0, 0, 2},
        {"Open Recent", "", 1, 2, 0, 1},
        {"First", "", 3, 0, 0, 1, 1}
    };
    for (int i = 4; i < 4096; ++i)
        rows[i] = rows[1];
    for (int i = 0; i < 2; ++i) {
        windows[i] = wl_compositor_create_surface(compositor);
        clients[i] = cf_connect(display, windows[i]);
        assert(clients[i]);
        rows[3].label = i ? "Second" : "First";
        int count = i ? 4096 : 4;
        double start = millis();
        assert(cf_publish(clients[i], rows, count, 1) == 0);
        printf("%d rows, initial Wayland round trip %.3f ms\n", count, millis() - start);
    }
    // Dispatch in reverse order. Both windows share one display and process,
    // but an event must stay on the queue of the window that owned its item.
    for (int i = 1; i >= 0; --i) {
        struct connection *client = clients[i];
        uint32_t ids[64];
        int n = cf_wait(client, control[0], ids);
        assert(n == 3 && ids[0] == 0 && ids[1] == 0 && ids[2] == 4);
        assert(wl_display_roundtrip_queue(display, client->queue) >= 0);
        rows[3].label = i ? "Second" : "First";
        rows[3].enabled = 0;
        rows[3].changed = 1;
        assert(cf_publish(client, rows, i ? 4096 : 4, 0) == 0);
        assert(wl_display_roundtrip_queue(display, client->queue) >= 0);
        assert(!client->used);
        cf_release(client);
        assert(wl_display_roundtrip(display) >= 0);
        wl_proxy_destroy((struct wl_proxy *)windows[i]);
    }
    wl_compositor_destroy(compositor);
    wl_registry_destroy(registry);
    wl_display_disconnect(display);
    close(control[0]);
    close(control[1]);
    pthread_join(server, NULL);
    puts("Both window queues, nested opens, action delivery, disabled updates and detach passed");
    return 0;
}
