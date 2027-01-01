// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <wayland-server.h>
#include "compositor/menu_model.h"
#include "compositor/surface_observer.h"

// The protocol test has no desktop, input devices or rendering. Each surface
// resource is a distinct top-level. No seat means a zero activation serial.
namespace cutefish::compositor {
struct Surface {
    std::shared_ptr<MenuModel> main, dock;
    base::Subscription updated, changed;
    int opened = 0;
    bool disabled = false;

    auto mainMenu() { return main; }
    auto dockMenu() { return dock; }
    void setMainMenu(std::shared_ptr<MenuModel> model);
    void setDockMenu(std::shared_ptr<MenuModel> model) { dock = model; }
    void addSurfaceObserver(SurfaceObserver *) {}
    void removeSurfaceObserver(SurfaceObserver *) {}
};
}

namespace cutefish::wayland {
struct SerialTracker {
    enum { OTHER_EVENT };
    unsigned nextSerial(int) { return 0; }
};
struct Seat {
    Seat *selection() { return this; }
    Seat *primarySelection() { return this; }
    void recordSerial(wl_client *, uint32_t) {}
};
struct WaylandSeat {
    SerialTracker *serialTracker;
    Seat *seat;
};
inline bool toplevelShellSurfaceForSurface(wl_resource *resource) { return resource != nullptr; }
}
