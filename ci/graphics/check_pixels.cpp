// SPDX-License-Identifier: GPL-3.0-or-later
#include "wayland_pixels.h"
#include <cassert>
#include <cstdio>
#include <vector>
int main() {
    for (int w : {1, 15, 16, 17, 1280, 1600, 1920}) {
        const int h = w < 32 ? 7 : w*9/16;
        const int stride = w + 13;
        std::vector<uint8_t> src(w*h*4);
        std::vector<uint8_t> dst(stride*h*4, 0x5a);
        for (size_t i = 0; i < src.size(); ++i) src[i] = (i * 97 + i / 73) % 251;
        auto copy = [&](int tag) {
            return writeWaylandPixels(dst.data(),stride,src.data(),src.size(),w,h,tag);
        };
        assert(!copy(63) && !copy(68));
        assert(!writeWaylandPixels(dst.data(),w-1,src.data(),src.size(),w,h,64));
        assert(!writeWaylandPixels(dst.data(),stride,src.data(),src.size()-1,w,h,64));
        for (int tag = 64; tag <= 67; ++tag) {
            assert(copy(tag));
            for (int y = 0; y < h; ++y) {
                auto* line = dst.data() + y*stride*4;
                for (int x = 0; x < w; ++x) {
                    auto* input = src.data() + ((tag % 2 ? h-1-y : y)*w+x)*4;
                    assert(line[4*x] == input[tag < 66 ? 2 : 0]);
                    assert(line[4*x+1] == input[1]);
                    assert(line[4*x+2] == input[tag < 66 ? 0 : 2]);
                    assert(line[4*x+3] == 255);
                }
                for (int i = w*4; i < stride*4; ++i) assert(line[i] == 0x5a);
            }
        }
    }
    puts("Verified ARM64 Wayland conversion, orientation, alpha, padding and bounds");
}
