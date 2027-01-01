// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

struct wl_display;
struct wl_global;

namespace cutefish::wayland {
wl_global* createKdeDecorationGlobal(wl_display* display);
}
