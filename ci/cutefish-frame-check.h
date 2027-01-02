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
luminux_frame_check_v1_status probeStatus(wl_client *client, wl_resource *resource, uint32_t phase)
{
    if (phase > 1 || !resource || wl_resource_get_client(resource) != client)
        return LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
    auto *surface = getUserDataAs<compositor::Surface>(resource);
    if (!surface || surface->hasRole())
        return LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
    auto buffer = surface->buffer();
    if (!buffer || !buffer->pixels())
        return LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
    if (buffer->size() != base::Size(760,450) || buffer->stride() < 760 * 4)
        return LUMINUX_FRAME_CHECK_V1_STATUS_GEOMETRY;
    const auto format = buffer->format();
    if (format == render::PixelFormat::Bgrx8888 || format == render::PixelFormat::Rgbx8888)
        return LUMINUX_FRAME_CHECK_V1_STATUS_ALPHA;
    if (format != render::PixelFormat::Bgra8888 && format != render::PixelFormat::Rgba8888)
        return LUMINUX_FRAME_CHECK_V1_STATUS_FORMAT;

    // Wayland's first row is at the top. The client GL texture starts at
    // the bottom. Include half-alpha premultiplied green and non-grey B/R.
    constexpr int rgba[4][4] = {{255,0,0,255}, {0,128,0,128}, {0,0,255,255}, {255,255,0,255}};
    bool clear = true, colorsMatch = true, alphaMatches = true;
    buffer->beginPixelAccess();
    for (int y : {4,112,337,445}) {
        for (int x : {4,190,570,755}) {
            const auto *p = buffer->pixels() + size_t(y) * buffer->stride() + x * 4;
            const int i = (2 * (y < 225) + (x >= 380)) ^ int(phase);
            clear &= (p[0] | p[1] | p[2] | p[3]) == 0;
            for (int c = 0; c < 3; ++c) {
                const int channel = format == render::PixelFormat::Bgra8888 ? 2 - c : c;
                const int delta = int(p[channel]) - rgba[i][c];
                colorsMatch &= delta >= -1 && delta <= 1;
            }
            const int alpha = int(p[3]) - rgba[i][3];
            alphaMatches &= alpha >= -1 && alpha <= 1;
        }
    }
    if (!buffer->endPixelAccess())
        return LUMINUX_FRAME_CHECK_V1_STATUS_UNAVAILABLE;
    if (clear)
        return LUMINUX_FRAME_CHECK_V1_STATUS_CLEAR;
    if (!alphaMatches)
        return LUMINUX_FRAME_CHECK_V1_STATUS_ALPHA;
    return colorsMatch ? LUMINUX_FRAME_CHECK_V1_STATUS_MATCHED : LUMINUX_FRAME_CHECK_V1_STATUS_COLOR;
}

void verifyFrame(wl_client *client, wl_resource *check, wl_resource *surface, uint32_t phase)
{
    luminux_frame_check_v1_send_result(check, probeStatus(client, surface, phase));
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
