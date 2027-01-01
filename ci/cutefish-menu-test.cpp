// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-menu-policy.h"
#include <cassert>
#include <map>
#include <vector>

struct Registration {
    uint32_t windowId;
    uint32_t pid;
};

struct Model {
    struct Item {
        int32_t parent;
        bool visible = true;
        bool enabled = true;
        bool separator = false;
        bool hasSubmenu = false;
        std::vector<int32_t> children{};
    };
    std::map<int32_t, Item> items{{1, {0, true, true, false, true, {2}}}, {2, {1}}};
    const Item *item(int32_t id) const
    {
        const auto found = items.find(id);
        return found == items.end() ? nullptr : &found->second;
    }
};

int main()
{
    using namespace luminux::menus;
    std::vector<Registration> exports{{10, 200}, {11, 200}, {10, 300}, {12, 0}};
    assert(registration(exports, 10, 200) == &exports[0]);
    assert(registration(exports, 11, 200) == &exports[1]);
    assert(registration(exports, 10, 300) == &exports[2]);
    assert(!registration(exports, 0, 200));
    assert(!registration(exports, 12, 0));
    assert(!registration(exports, 11, 300));
    exports.push_back({11, 200});
    assert(!registration(exports, 11, 200));
    exports.pop_back();
    exports.erase(exports.begin());
    assert(!registration(exports, 10, 200));

    Model model;
    assert(!actionable(model, 1));
    assert(actionable(model, 2));
    model.items.at(1).enabled = false;
    assert(!actionable(model, 2));
    model.items.at(1).enabled = true;
    model.items.at(2).visible = false;
    assert(!actionable(model, 2));
    model.items.at(2).visible = true;
    model.items.at(2).separator = true;
    assert(!actionable(model, 2));
    model.items.at(2).separator = false;
    model.items.at(1).parent = 2;
    assert(!actionable(model, 2));
    model.items.erase(1);
    assert(!actionable(model, 2));
}
