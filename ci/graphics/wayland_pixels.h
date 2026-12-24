// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <arm_neon.h>
#include <cstddef>
#include <cstdint>

// The ARM64 guest is little endian. wl_shm XRGB/ARGB bytes are BGRA,
// XBGR/ABGR bytes are RGBA. Android's RGBA stride is measured in pixels.
inline bool writeWaylandPixels(uint8_t* dst, uint32_t stride, const uint8_t* src,
                               size_t bytes, int width, int height, int tag,
                               const uint64_t* tiles = nullptr) {
    if (!src || !dst || tag < 64 || tag > 67 || width <= 0 || width > 1920 ||
        height <= 0 || height > 1080 || stride < uint32_t(width) ||
        bytes != size_t(width) * height * 4) return false;
    const uint64_t full = (UINT64_C(1) << ((width+31)/32))-1;
    if (tiles) {
        for (int row = 0; row < (height+31)/32; ++row)
            if (tiles[row] & ~full) return false;
    }
    const auto alpha = vdupq_n_u8(255);
    for (int y = 0; y < height; ++y) {
        auto* out = dst + size_t(y) * stride * 4;
        auto* in = src + size_t(tag & 1 ? height - y - 1 : y) * width * 4;
        uint64_t bits = tiles ? tiles[y/32] : full;
        while (bits) {
            // Up to 60 columns, so the complement always has a set bit.
            const int first = __builtin_ctzll(bits);
            const int next = first + __builtin_ctzll(~(bits >> first));
            bits &= ~UINT64_C(0) << next;
            const int end = next*32 < width ? next*32 : width;
            int x = first*32;
            for (; x + 16 <= end; x += 16) {
                const auto pixel = vld4q_u8(in + 4*x);
                uint8x16x4_t rgba;
                rgba.val[0] = pixel.val[tag & 2 ? 0 : 2];
                rgba.val[1] = pixel.val[1];
                rgba.val[2] = pixel.val[tag & 2 ? 2 : 0];
                rgba.val[3] = alpha;
                vst4q_u8(out + 4*x, rgba);
            }
            for (; x < end; ++x) {
                out[4*x]   = in[4*x + (tag & 2 ? 0 : 2)];
                out[4*x+1] = in[4*x+1];
                out[4*x+2] = in[4*x + (tag & 2 ? 2 : 0)];
                out[4*x+3] = 255;
            }
        }
    }
    return true;
}
