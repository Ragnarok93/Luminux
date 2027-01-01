// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <cstdint>

namespace luminux::menus {

// An XID is only meaningful on XWayland. The D-Bus sender must also be
// the local process identified by X-Resource. Two matches are ambiguous.
template<class Registrations>
const typename Registrations::value_type *registration(const Registrations &registrations,
                                                       uint32_t xid, uint32_t owner)
{
    if (!xid || !owner)
        return nullptr;
    const typename Registrations::value_type *match = nullptr;
    for (const auto &entry : registrations) {
        if (entry.windowId != xid || entry.pid != owner)
            continue;
        if (match)
            return nullptr;
        match = &entry;
    }
    return match;
}

// Validate the live ancestry again on release. A menu can change while
// open, e.g. a document goes read-only or a plugin unloads.
template<class Model>
bool actionable(const Model &model, int32_t id)
{
    if (id <= 0)
        return false;
    for (unsigned depth = 0; depth < 64; ++depth) {
        const auto *item = model.item(id);
        if (!item || !item->visible || !item->enabled || item->separator)
            return false;
        if (!depth && (item->hasSubmenu || !item->children.empty()))
            return false;
        if (item->parent == 0)
            return true;
        id = item->parent;
    }
    return false;
}

} // namespace luminux::menus
