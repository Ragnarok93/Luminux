// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-artcraft-actions.h"
#include <cassert>
#include <set>
#include <utility>

using luminux::artcraft::actions;
using namespace std::string_view_literals;

static std::string_view label(std::string_view app, char key, bool shift = false)
{
    for (const auto &action : actions(app)) {
        if (action.key == key && action.shift == shift)
            return action.label;
    }
    return {};
}

int main()
{
    for (const auto app : {"photocraft"sv, "vectorcraft"sv, "filmcraft"sv, "lightcraft"sv,
                           "effectcraft"sv, "designcraft"sv, "pdfcraft"sv, "anicraft"sv,
                           "texturecraft"sv, "materialcraft"sv}) {
        std::set<std::pair<char, bool>> seen;
        bool editing = false;
        for (const auto &action : actions(app)) {
            if (action.menu == "Edit"sv)
                editing = true;
            assert(action.menu == (editing ? "Edit"sv : "File"sv));
            assert(*action.label && action.key >= 'a' && action.key <= 'z');
            assert(seen.emplace(action.key, action.shift).second);
        }
        assert(label(app, 'o').starts_with("Open"));
        assert(label(app, 's') == (app == "lightcraft" ? "Save Metadata to File" : "Save"));
        const bool saveAs = app != "lightcraft" && app != "texturecraft";
        assert(label(app, 's', true) == (saveAs ? "Save As…" : ""));
        assert(label(app, 'z') == "Undo");
        const bool redoY = app == "anicraft" || app == "materialcraft" || app == "texturecraft";
        assert(label(app, redoY ? 'y' : 'z', !redoY) == "Redo");
    }
    assert(label("pdfcraft", 'n').empty());
    assert(label("filmcraft", 'n') == "New Sequence…");
    assert(label("effectcraft", 'n') == "New Composition…");
    assert(label("lightcraft", 'i', true) == "Import Photos…");
    assert(label("lightcraft", 'e', true).empty());
    assert(label("texturecraft", 'e', true) == "Export Textures…");
    assert(label("materialcraft", 'e', true) == "Export Outputs…");
    for (const auto *app : {"", "othercraft", "PhotoCraft", "photocraft-extra", "ai.storyteller.photocraft"})
        assert(actions(app).empty());
}
