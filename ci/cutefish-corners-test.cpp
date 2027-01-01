// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the actual Cutefish snap geometry and toolkit on Debian ARM64.
#include "wm/window_snap.h"
#include "wm/work_area.h"

#include <cassert>
#include <cstdio>

using namespace cutefish;
using namespace cutefish::wm;

static SnapType fit(SnapType type, const base::Rect &work, const base::Size &minimum, const base::Size &maximum)
{
    return fitSnap(type, [&](WindowStateType state) {
        return fitsSnapBounds(state, work, minimum, maximum);
    });
}

static void checkDock()
{
    ExclusiveZones zones;
    int dock, panel;
    zones.set(&panel, ScreenEdge::Top, 32, "internal");
    zones.set(&dock, ScreenEdge::Bottom, 92, "internal", true);
    const base::Rect output(0, 0, 1280, 720);
    const auto edge = zones.yieldingEdge("internal", false);
    assert(edge == ScreenEdge::Bottom);
    assert(!zones.yieldingEdge("external", true));
    const auto area = [&](WindowStateType state) {
        return zones.apply(output, "internal", false, snapTouchesEdge(state, *edge));
    };
    for (auto type : {SnapType::TopLeft, SnapType::TopRight, SnapType::BottomLeft,
                      SnapType::BottomRight, SnapType::Primary, SnapType::Secondary}) {
        const auto state = snapStateType(type);
        const auto bounds = snapBounds(type, output);
        assert(snapTouchesEdge(state, ScreenEdge::Left) == (bounds.left() == output.left()));
        assert(snapTouchesEdge(state, ScreenEdge::Right) == (bounds.right() == output.right()));
        assert(snapTouchesEdge(state, ScreenEdge::Bottom) == (bounds.bottom() == output.bottom()));
        assert(area(state) == base::Rect(0, 32, 1280, bounds.bottom() == 720 ? 688 : 596));
    }
    const auto fits = [&](WindowStateType state) {
        return fitsSnapBounds(state, area(state), {400, 300}, {});
    };
    assert(fitSnap(SnapType::BottomLeft, fits) == SnapType::BottomLeft);
    assert(fitSnap(SnapType::TopLeft, fits) == SnapType::Primary);
    // The top quarter fits the reserved area but its half would be too tall.
    assert(fitSnap(SnapType::TopRight, [&](WindowStateType state) {
        return fitsSnapBounds(state, area(state), {400, 290}, {700, 310});
    }) == SnapType::TopRight);
    zones.set(&dock, ScreenEdge::Left, 92, {}, true);
    assert(zones.yieldingEdge("external", true) == ScreenEdge::Left);
    assert(!zones.yieldingEdge("internal", false));
    zones.set(&dock, ScreenEdge::Right, 92, "internal");
    assert(!zones.yieldingEdge("internal", true));
    assert(zones.apply(output, "internal", true, true) == base::Rect(0, 32, 1188, 688));
    zones.set(&dock, ScreenEdge::Right, 0, "internal");
    assert(zones.apply(output, "internal", true) == base::Rect(0, 32, 1280, 688));
    std::puts("Verified Smart Hide edges, output isolation, size fallback and permanent panel");
}

int main()
{
    checkDock();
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
        assert(fit(type, work, slot.size(), {}) == type);
        assert(fit(type, work, {642, 1}, {}) == SnapType::None);
        assert(fit(type, work, {1, 1}, {600, 700}) == SnapType::None);
    }
    // A tall client must see the same half-window target in preview and on release.
    assert(fit(SnapType::TopLeft, work, {640, 351}, {}) == SnapType::Primary);
    assert(fit(SnapType::BottomRight, work, {641, 352}, {}) == SnapType::Secondary);
    assert(fit(SnapType::BottomRight, work, {641, 702}, {}) == SnapType::None);
    assert(fit(SnapType::TopRight, {}, {1, 1}, {}) == SnapType::None);
    const base::Rect desktop(0, 0, 1920, 1080);
    assert(snapTypeAt({1918, 1079}, desktop, desktop) == SnapType::BottomRight);
    assert(snapBounds(SnapType::BottomRight, desktop) == base::Rect(960, 540, 960, 540));
    std::puts("Verified Cutefish corner targets, half windows, maximize and size constraints");
}
