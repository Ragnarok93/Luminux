// SPDX-License-Identifier: GPL-3.0-or-later
// All objects and callbacks live on one private event queue. winit keeps
// ownership of the display, the xdg_toplevel and the keyboard.
#include "protocol.h"
#include <errno.h>
#include <poll.h>
#include <stdlib.h>
#include <string.h>

struct row {
    const char *label, *key;
    uint32_t parent, kind, role, enabled, state, modifiers, changed;
};

struct entry {
    struct connection *owner;
    struct cutefish_menu_item_v1 *item;
    struct cutefish_menu_v1 *menu;
    uint32_t count, id;
};

struct connection {
    struct wl_display *display;
    struct wl_surface *surface;
    struct wl_event_queue *queue;
    struct wl_registry *registry;
    struct cutefish_main_menu_manager_v1 *manager;
    uint32_t name, count, events[64], used;
    struct entry *entries;
    int failed;
};

static void global(void *data, struct wl_registry *registry, uint32_t name,
                   const char *interface, uint32_t version)
{
    struct connection *c = data;
    if (version && !c->manager && strcmp(interface, cutefish_main_menu_manager_v1_interface.name) == 0) {
        c->manager = wl_registry_bind(registry, name, &cutefish_main_menu_manager_v1_interface, 1);
        c->name = name;
    }
}

static void removed(void *data, struct wl_registry *registry, uint32_t name)
{
    (void)registry;
    struct connection *c = data;
    if (c->name == name)
        c->failed = 1;
}

static void will_open(void *data, struct cutefish_menu_v1 *menu, uint32_t serial)
{
    struct connection *c = data;
    // This tree is eager. A subsequent state change updates the same objects.
    cutefish_menu_v1_ready(menu, serial);
    if (c->used < 64)
        c->events[c->used++] = 0;
}

static void closed(void *data, struct cutefish_menu_v1 *menu)
{
    (void)data;
    (void)menu;
}

static void activated(void *data, struct cutefish_menu_item_v1 *item, uint32_t serial)
{
    (void)item;
    (void)serial;
    struct entry *e = data;
    struct connection *c = e->owner;
    if (c->used < 64)
        c->events[c->used++] = e->id;
}

static const struct wl_registry_listener globals = { global, removed };
static const struct cutefish_menu_v1_listener menus = { will_open, closed };
static const struct cutefish_menu_item_v1_listener items = { activated };

static void clear(struct connection *c)
{
    for (uint32_t i = 0; i < c->count; ++i) {
        if (c->entries[i].menu)
            cutefish_menu_v1_destroy(c->entries[i].menu);
        if (c->entries[i].item)
            cutefish_menu_item_v1_destroy(c->entries[i].item);
    }
    free(c->entries);
    c->entries = NULL;
    c->count = c->used = 0;
}

void cf_release(struct connection *c)
{
    clear(c);
    if (c->manager)
        cutefish_main_menu_manager_v1_destroy(c->manager);
    if (c->registry)
        wl_registry_destroy(c->registry);
    if (c->queue)
        wl_event_queue_destroy(c->queue);
    wl_display_flush(c->display);
    free(c);
}

struct connection *cf_connect(struct wl_display *display, struct wl_surface *surface)
{
    struct connection *c = calloc(1, sizeof(*c));
    if (!c)
        return NULL;
    c->display = display;
    c->surface = surface;
    c->queue = wl_display_create_queue(display);
    struct wl_display *wrapper = wl_proxy_create_wrapper(display);
    if (wrapper && c->queue) {
        wl_proxy_set_queue((struct wl_proxy *)wrapper, c->queue);
        c->registry = wl_display_get_registry(wrapper);
    }
    if (wrapper)
        wl_proxy_wrapper_destroy(wrapper);
    if (!c->registry || wl_registry_add_listener(c->registry, &globals, c) < 0 ||
        wl_display_roundtrip_queue(display, c->queue) < 0 || !c->manager || c->failed) {
        cf_release(c);
        return NULL;
    }
    return c;
}

// Ordered preorder rows. The Rust side checks roles, counts and indices.
// A replaced command gets a fresh protocol object. Wayland discards queued
// events for a destroyed proxy instead of calling a reused row number.
int cf_publish(struct connection *c, const struct row *rows, uint32_t count, int rebuild)
{
    int first = !c->count;
    if (rebuild) {
        clear(c);
        c->entries = calloc(count + 1, sizeof(*c->entries));
        if (!c->entries)
            return -1;
        c->count = count + 1;
        c->entries[0].menu = cutefish_main_menu_manager_v1_create_menu(c->manager);
        if (!c->entries[0].menu || cutefish_menu_v1_add_listener(c->entries[0].menu, &menus, c) < 0)
            return -1;
    }
    if (c->count != count + 1)
        return -1;
    for (uint32_t i = 1; i <= count; i++) {
        const struct row *r = rows + i - 1;
        struct entry *e = &c->entries[i];
        if (rebuild) {
            if (r->parent >= i || !c->entries[r->parent].menu)
                return -1;
            struct entry *parent = &c->entries[r->parent];
            e->owner = c;
            e->id = i;
            e->item = cutefish_main_menu_manager_v1_create_item(c->manager, r->kind == 1);
            if (!e->item || cutefish_menu_item_v1_add_listener(e->item, &items, e) < 0)
                return -1;
            if (r->kind == 2) {
                e->menu = cutefish_main_menu_manager_v1_create_menu(c->manager);
                if (!e->menu || cutefish_menu_v1_add_listener(e->menu, &menus, c) < 0)
                    return -1;
                cutefish_menu_v1_set_role(e->menu, r->role);
                cutefish_menu_item_v1_set_submenu(e->item, e->menu);
            }
            cutefish_menu_v1_insert_item(parent->menu, e->item, parent->count++);
        }
        if ((rebuild || r->changed) && r->kind != 1) {
            cutefish_menu_item_v1_set_title(e->item, r->label);
            cutefish_menu_item_v1_set_enabled(e->item, r->enabled);
            cutefish_menu_item_v1_set_state(e->item, r->state);
            cutefish_menu_item_v1_set_key_equivalent(e->item, r->key, r->modifiers);
        }
    }
    if (rebuild)
        cutefish_main_menu_manager_v1_set_main_menu(c->manager, c->surface, c->entries[0].menu);
    if (first && wl_display_roundtrip_queue(c->display, c->queue) < 0)
        return -1;
    return c->failed || (wl_display_flush(c->display) < 0 && errno != EAGAIN) ? -1 : 0;
}

// Wait on the client queue and an in-process wake socket. Never dispatch
// winit's queue. Every prepare_read gets exactly one read or cancellation.
int cf_wait(struct connection *c, int control, uint32_t *events)
{
    while (!c->used) {
        if (wl_display_dispatch_queue_pending(c->display, c->queue) < 0 || c->failed)
            return -1;
        if (c->used)
            break;
        if (wl_display_prepare_read_queue(c->display, c->queue) < 0)
            continue;
        struct pollfd fds[] = {{control, POLLIN, 0}, {wl_display_get_fd(c->display), POLLIN, 0}};
        if (wl_display_flush(c->display) < 0 && errno == EAGAIN)
            fds[1].events |= POLLOUT;
        int n;
        do {
            n = poll(fds, 2, -1);
        } while (n < 0 && errno == EINTR);
        if (n > 0 && (fds[1].revents & POLLIN)) {
            if (wl_display_read_events(c->display) < 0)
                return -1;
        } else {
            wl_display_cancel_read(c->display);
        }
        if (n < 0 || (fds[1].revents & (POLLERR | POLLHUP | POLLNVAL)))
            return -1;
        if (fds[0].revents)
            return 0;
    }
    wl_display_flush(c->display);
    int n = (int)c->used;
    memcpy(events, c->events, n * sizeof(uint32_t));
    c->used = 0;
    return n;
}
