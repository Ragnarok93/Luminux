// SPDX-License-Identifier: GPL-3.0-or-later
#include "host.h"
#include "wayland/protocols/main_menu.h"
#include "wayland/server_util.h"
#include <cassert>

using namespace cutefish::compositor;
static Surface surfaces[2];
static unsigned nextSurface;

namespace cutefish::wayland {
Surface *surfaceFromResource(wl_resource *resource)
{
    return getUserDataAs<Surface>(resource);
}
}

void Surface::setMainMenu(std::shared_ptr<MenuModel> model)
{
    main = model;
    if (!model)
        return;
    const auto *file = model->item(model->root().children.at(0));
    assert(file->label == "File" && file->hasSubmenu && file->enabled);
    const auto *nested = model->item(file->children.at(1));
    assert(nested->label == "Open Recent" && nested->hasSubmenu);
    const auto *entry = model->item(nested->children.at(0));
    assert(entry->label == (this == surfaces ? "First" : "Second"));
    assert(entry->enabled && entry->toggleState == 1);
    if (this == &surfaces[1]) {
        // The upstream protocol allocator is process-wide. Another window's
        // identifier must not resolve or activate from this model.
        const auto &other = surfaces[0].main;
        assert(other && !other->item(entry->id));
        other->activate(entry->id);
    }
    const auto *unavailable = model->item(file->children.at(0));
    assert(!unavailable->enabled);
    updated = model->menuUpdated.connect([this](int id) {
        if (id > 0)
            ++opened;
    });
    changed = model->itemChanged.connect([this, target = entry->id](int id) {
        if (id == target && main && main->item(id) && !main->item(id)->enabled) {
            disabled = true;
            main->activate(id);
        }
    });
    model->aboutToShow(file->id);
    model->aboutToShow(nested->id);
    model->activate(unavailable->id);
    model->activate(entry->id);
}

static void makeSurface(wl_client *client, wl_resource *, uint32_t id)
{
    assert(nextSurface < 2);
    auto *resource = wl_resource_create(client, &wl_surface_interface, 1, id);
    wl_resource_set_implementation(resource, nullptr, &surfaces[nextSurface++], nullptr);
}

static void bindCompositor(wl_client *client, void *, uint32_t, uint32_t id)
{
    static const struct wl_compositor_interface impl = {makeSurface, nullptr};
    auto *resource = wl_resource_create(client, &wl_compositor_interface, 1, id);
    wl_resource_set_implementation(resource, &impl, nullptr, nullptr);
}

static bool done;
static void finish(wl_listener *, void *) { done = true; }

extern "C" void *run_server(void *fd)
{
    auto *display = wl_display_create();
    assert(display);
    auto *client = wl_client_create(display, *static_cast<int *>(fd));
    assert(client);
    wl_listener term{};
    term.notify = finish;
    wl_client_add_destroy_listener(client, &term);
    assert(wl_global_create(display, &wl_compositor_interface, 1, nullptr, bindCompositor));
    assert(cutefish::wayland::createMainMenuGlobal(display, nullptr));
    auto *loop = wl_display_get_event_loop(display);
    while (!done) {
        wl_event_loop_dispatch(loop, 100);
        wl_display_flush_clients(display);
    }
    for (const auto &surface : surfaces)
        assert(surface.opened >= 2 && surface.disabled && !surface.main);
    wl_display_destroy(display);
    return nullptr;
}
