// SPDX-License-Identifier: GPL-3.0
#pragma once

// The copy fence belongs to the output. Presentation state belongs to a
// particular swapchain image. A legacy output has no presentation fence.
template<class Fence> struct PresentSlot {
    Fence fence{};
    bool pending=false;

    template<class Wait,class Reset> bool reuse(Wait wait,Reset reset) {
        if (!pending || !fence) return true;
        if (!wait(fence) || !reset(fence)) return false;
        pending=false;
        return true;
    }

    template<class Wait,class Destroy> void retire(Wait wait,Destroy destroy) {
        if (!fence) return;
        if (pending) wait(fence);
        destroy(fence);
    }
};
