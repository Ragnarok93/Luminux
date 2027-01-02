// SPDX-License-Identifier: GPL-3.0-or-later
#include "wayland_pixels.h"
#include "present_slot.h"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <vector>
int main() {
    // Only the reacquired image may recycle its fence. A fresh fence or a
    // transfer completion alone gives no permission to retire an old chain.
    {
        std::vector<int> events;
        auto wait=[&](int f){events.push_back(f);return true;};
        auto reset=[&](int f){events.push_back(-f);return true;};
        auto destroy=[&](int f){events.push_back(10+f);};
        PresentSlot<int> image{1,false},slow{2,true},legacy{0,true};
        assert(image.reuse(wait,reset));
        assert(legacy.reuse(wait,reset));
        legacy.retire(wait,destroy);
        assert(events.empty());
        image.pending=true;
        assert(!slow.reuse([](int){return false;},reset));
        assert(slow.pending && events.empty());
        assert(image.reuse(wait,reset));
        assert(!image.pending && slow.pending);
        image.retire(wait,destroy);
        slow.retire(wait,destroy);
        assert((events==std::vector<int>{1,-1,11,2,12}));
        puts("Verified per-image presentation fence reuse and retirement after a delayed wait");
    }
    for (int w : {1, 15, 16, 17, 103, 1280, 1600, 1920}) {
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
            const auto reference = dst;
            std::vector<uint64_t> tiles((h+31)/32);
            tiles.back() = UINT64_C(1)<<63;
            auto partial = [&]() {
                return writeWaylandPixels(dst.data(),stride,src.data(),src.size(),w,h,tag,tiles.data());
            };
            assert(!partial() && dst == reference);
            for (size_t row=0; row<tiles.size(); ++row) {
                tiles[row] = row%3 ? UINT64_C(0xd3d3d3d3d3d3d3d3) : 0;
                tiles[row] &= (UINT64_C(1)<<((w+31)/32))-1;
            }
            std::fill(dst.begin(),dst.end(),0x5a);
            assert(partial());
            for (int y=0; y<h; ++y) {
                for (int x=0; x<stride; ++x) {
                    bool changed = x<w && ((tiles[y/32]>>(x/32))&1);
                    for (int c=0;c<4;++c) {
                        int i = (y*stride+x)*4+c;
                        assert(dst[i] == (changed ? reference[i] : 0x5a));
                    }
                }
            }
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
    puts("Verified ARM64 Wayland conversion, partial tiles, orientation, alpha, padding and bounds");
}
