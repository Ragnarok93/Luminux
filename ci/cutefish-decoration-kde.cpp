// SPDX-License-Identifier: GPL-3.0-or-later
// GTK 3 and GTK 4 use KDE's original per-wl_surface negotiation on Debian 13.
// The surface stores only the pending choice. The normal Cutefish frame and
// its close, minimize, maximize, restore and drag handling do all the work.
#include "wayland/protocols/kde_decoration.h"

#include <kde-decoration-server-protocol.h>
#include <memory>
#include <new>
#include <optional>

#include "compositor/surface.h"
#include "wayland/server_util.h"

namespace cutefish::wayland {
namespace {

constexpr uint32_t kServer = ORG_KDE_KWIN_SERVER_DECORATION_MODE_SERVER;
constexpr uint32_t kClient = ORG_KDE_KWIN_SERVER_DECORATION_MODE_CLIENT;
constexpr uint32_t kNone = ORG_KDE_KWIN_SERVER_DECORATION_MODE_NONE;

class KdeDecoration final
{
public:
    explicit KdeDecoration(compositor::Surface* surface) : m_surface(surface->lifetimeToken())
    {
        surface->setKdeServerDecoration(true);
    }

    ~KdeDecoration()
    {
        if (auto* surface = *m_surface)
            surface->setKdeServerDecoration(std::nullopt);
    }

    void request(uint32_t mode)
    {
        if (auto* surface = *m_surface)
            surface->setKdeServerDecoration(mode == kServer);
    }

private:
    // Cutefish clears the pointer at surface destruction. The proxy can
    // outlive its target without retaining a window or observing each frame.
    std::shared_ptr<compositor::Surface*> m_surface;
};

void release(wl_client*, wl_resource* resource)
{
    wl_resource_destroy(resource);
}

void requestMode(wl_client* client, wl_resource* resource, uint32_t mode)
{
    if (mode != kServer && mode != kClient && mode != kNone) {
        wl_client_post_implementation_error(client, "Invalid server decoration mode");
        return;
    }
    // Acknowledge explicit client requests, including GTK header bars.
    // Forcing server mode here would cause GTK to repeat its request.
    getUserDataAs<KdeDecoration>(resource)->request(mode);
    org_kde_kwin_server_decoration_send_mode(resource, mode);
}

const struct org_kde_kwin_server_decoration_interface kDecoration = {release, requestMode};

void create(wl_client* client, wl_resource* manager, uint32_t id, wl_resource* target)
{
    auto* surface = surfaceFromResource(target);
    if (!surface || surface->kdeServerDecoration().has_value()) {
        wl_client_post_implementation_error(client, "Expected one decoration per live wl_surface");
        return;
    }
    auto* resource = wl_resource_create(client, &org_kde_kwin_server_decoration_interface,
                                        wl_resource_get_version(manager), id);
    if (!resource) {
        wl_client_post_no_memory(client);
        return;
    }
    try {
        setImplementation(resource, &kDecoration, std::make_unique<KdeDecoration>(surface));
    } catch (const std::bad_alloc&) {
        wl_resource_destroy(resource);
        wl_client_post_no_memory(client);
        return;
    }
    org_kde_kwin_server_decoration_send_mode(resource, kServer);
}

const struct org_kde_kwin_server_decoration_manager_interface kManager = {create};

void bindManager(wl_client* client, void*, uint32_t, uint32_t id)
{
    auto* manager = wl_resource_create(client, &org_kde_kwin_server_decoration_manager_interface, 1, id);
    if (!manager) {
        wl_client_post_no_memory(client);
        return;
    }
    wl_resource_set_implementation(manager, &kManager, nullptr, nullptr);
    org_kde_kwin_server_decoration_manager_send_default_mode(manager, kServer);
}

} // namespace

wl_global* createKdeDecorationGlobal(wl_display* display)
{
    return wl_global_create(display, &org_kde_kwin_server_decoration_manager_interface,
                            1, nullptr, bindManager);
}

} // namespace cutefish::wayland
