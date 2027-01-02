// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <luminux-frame-check-server-protocol.h>
#include "compositor/buffer.h"
#include "compositor/surface.h"
#include "wayland/server_util.h"

namespace cutefish::wayland {
namespace {

// Only the explicit test request reaches this code. There is no per-frame
// tracing, readback of user windows or reliance on matching process IDs.
bool matchesProbe(wl_client *client, wl_resource *resource, uint32_t phase)
{
    if (phase > 1 || !resource || wl_resource_get_client(resource) != client)
        return false;
    auto *surface = getUserDataAs<compositor::Surface>(resource);
    if (!surface || surface->hasRole())
        return false;
    auto buffer = surface->buffer();
    if (!buffer || buffer->format() != render::PixelFormat::Bgra8888 ||
        buffer->size() != base::Size(760,450) || !buffer->pixels())
        return false;

    // Wayland's first row is at the top. The client GL texture starts at
    // the bottom. Include half-alpha premultiplied green and non-grey B/R.
    constexpr int bgra[4][4] = {{0,0,255,255}, {0,128,0,128}, {255,0,0,255}, {0,255,255,255}};
    bool match = true;
    buffer->beginPixelAccess();
    for (int y : {4,112,337,445}) {
        for (int x : {4,190,570,755}) {
            const auto *p = buffer->pixels() + size_t(y) * buffer->stride() + x * 4;
            const int i = (2 * (y < 225) + (x >= 380)) ^ int(phase);
            for (int c = 0; c < 4; ++c) {
                const int delta = int(p[c]) - bgra[i][c];
                if (delta < -1 || delta > 1)
                    match = false;
            }
        }
    }
    return buffer->endPixelAccess() && match;
}

void verifyFrame(wl_client *client, wl_resource *check, wl_resource *surface, uint32_t phase)
{
    luminux_frame_check_v1_send_result(check, matchesProbe(client,surface,phase) ? 1 : 0);
}

void destroyCheck(wl_client *, wl_resource *resource)
{
    wl_resource_destroy(resource);
}

void bindFrameCheck(wl_client *client, void *, uint32_t, uint32_t id)
{
    static const struct luminux_frame_check_v1_interface handlers = {verifyFrame, destroyCheck};
    wl_resource *resource = wl_resource_create(client, &luminux_frame_check_v1_interface, 1, id);
    if (resource)
        wl_resource_set_implementation(resource, &handlers, nullptr, nullptr);
    else
        wl_client_post_no_memory(client);
}

} // namespace
} // namespace cutefish::wayland
