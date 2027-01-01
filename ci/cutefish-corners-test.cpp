// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the actual Cutefish snap geometry and toolkit on Debian ARM64.
#include "wm/window_snap.h"

#include <cassert>
#include <cstdio>

using namespace cutefish;
using namespace cutefish::wm;

int main()
{
    // Include an offset output, a top panel, a left dock and an odd work area.
    const base::Rect output(-1340, 100, 1340, 810);
    const base::Rect work(-1281, 132, 1281, 701);
    const auto hit = [&](int x, int y) { return snapTypeAt({double(x), double(y)}, work, output); };
    assert(hit(-1339, 101) == SnapType::TopLeft);
    assert(hit(-1, 101) == SnapType::TopRight);
    assert(hit(-1339, 908) == SnapType::BottomLeft);
    assert(hit(-1, 908) == SnapType::BottomRight);
    assert(hit(-1281, 400) == SnapType::Primary);
    assert(hit(-16, 400) == SnapType::Secondary);
    assert(hit(-640, 102) == SnapType::Maximize);
    assert(hit(-640, 400) == SnapType::None);
    assert(hit(-640, 908) == SnapType::None);
    assert(snapBounds(SnapType::Maximize, work) == work);
    assert(snapBounds(SnapType::Primary, work) == base::Rect(-1281, 132, 640, 701));
    assert(snapBounds(SnapType::Secondary, work) == base::Rect(-641, 132, 641, 701));
    assert(snapBounds(SnapType::TopLeft, work) == base::Rect(-1281, 132, 640, 350));
    assert(snapBounds(SnapType::TopRight, work) == base::Rect(-641, 132, 641, 350));
    assert(snapBounds(SnapType::BottomLeft, work) == base::Rect(-1281, 482, 640, 351));
    assert(snapBounds(SnapType::BottomRight, work) == base::Rect(-641, 482, 641, 351));
    for (const auto type : {SnapType::TopLeft, SnapType::TopRight, SnapType::BottomLeft,
                            SnapType::BottomRight, SnapType::Primary, SnapType::Secondary}) {
        const auto state = snapStateType(type);
        const auto slot = snapBounds(type, work);
        assert(isSnappedStateType(state));
        assert(areBoundsValidSnappedBounds(state, slot, work));
        assert(!areBoundsValidSnappedBounds(state, slot.adjusted(1, 1, -1, -1), work));
        assert(fitSnap(type, work, slot.size(), {}) == type);
        assert(fitSnap(type, work, {642, 1}, {}) == SnapType::None);
        assert(fitSnap(type, work, {1, 1}, {600, 700}) == SnapType::None);
    }
    // A tall client must see the same half-window target in preview and on release.
    assert(fitSnap(SnapType::TopLeft, work, {640, 351}, {}) == SnapType::Primary);
    assert(fitSnap(SnapType::BottomRight, work, {641, 352}, {}) == SnapType::Secondary);
    assert(fitSnap(SnapType::BottomRight, work, {641, 702}, {}) == SnapType::None);
    assert(fitSnap(SnapType::TopRight, {}, {1, 1}, {}) == SnapType::None);
    const base::Rect desktop(0, 0, 1920, 1080);
    assert(snapTypeAt({1918, 1079}, desktop, desktop) == SnapType::BottomRight);
    assert(snapBounds(SnapType::BottomRight, desktop) == base::Rect(960, 540, 960, 540));
    std::puts("Verified Cutefish corner targets, half windows, maximize and size constraints");
}
