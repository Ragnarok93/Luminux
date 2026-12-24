// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <arm_neon.h>
#include <cstddef>
#include <cstdint>

// The ARM64 guest is little endian. wl_shm XRGB/ARGB bytes are BGRA,
// XBGR/ABGR bytes are RGBA. Android's RGBA stride is measured in pixels.
inline bool writeWaylandPixels(uint8_t* dst, uint32_t stride, const uint8_t* src,
                               size_t bytes, int width, int height, int tag) {
    if (!src || !dst || tag < 64 || tag > 67 || width <= 0 || width > 1920 ||
        height <= 0 || height > 1080 || stride < uint32_t(width) ||
        bytes != size_t(width) * height * 4) return false;
    const auto alpha = vdupq_n_u8(255);
    for (int y = 0; y < height; ++y) {
        auto* out = dst + size_t(y) * stride * 4;
        auto* in = src + size_t(tag & 1 ? height - y - 1 : y) * width * 4;
        int x = 0;
        for (; x + 16 <= width; x += 16) {
            const auto pixel = vld4q_u8(in + 4*x);
            uint8x16x4_t rgba;
            rgba.val[0] = pixel.val[tag & 2 ? 0 : 2];
            rgba.val[1] = pixel.val[1];
            rgba.val[2] = pixel.val[tag & 2 ? 2 : 0];
            rgba.val[3] = alpha;
            vst4q_u8(out + 4*x, rgba);
        }
        for (; x < width; ++x) {
            out[4*x]   = in[4*x + (tag & 2 ? 0 : 2)];
            out[4*x+1] = in[4*x+1];
            out[4*x+2] = in[4*x + (tag & 2 ? 2 : 0)];
            out[4*x+3] = 255;
        }
    }
    return true;
}
