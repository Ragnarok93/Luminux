// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <string_view>
#include <vector>

namespace luminux::artcraft {

// The released Linux clients draw their own menus. These are the default
// accelerators in the command registries at the tags in artcraft.py. All
// include Control. Let the application handle context, dialogs and unsaved
// changes. Never guess a binding for an unknown application or command.
struct Action {
    const char *menu;
    const char *label;
    char key;
    bool shift = false;
};

inline std::vector<Action> actions(std::string_view slug)
{
    constexpr Action create{"File", "New…", 'n'}, open{"File", "Open…", 'o'};
    constexpr Action openProject{"File", "Open Project…", 'o'}, importFile{"File", "Import…", 'i'};
    constexpr Action save{"File", "Save", 's'}, saveAs{"File", "Save As…", 's', true};
    constexpr Action print{"File", "Print…", 'p'}, close{"File", "Close", 'w'};
    constexpr Action undo{"Edit", "Undo", 'z'}, redo{"Edit", "Redo", 'z', true};
    constexpr Action redoY{"Edit", "Redo", 'y'};
    constexpr Action cut{"Edit", "Cut", 'x'}, copy{"Edit", "Copy", 'c'}, paste{"Edit", "Paste", 'v'};

    // PhotoCraft's menu_catalog.rs and VectorCraft's menus/ui_commands.rs.
    if (slug == "photocraft")
        return {create, open, save, saveAs, print, close, undo, redo, cut, copy, paste};
    if (slug == "vectorcraft")
        return {create, open, {"File", "Place…", 'p', true}, save, saveAs, print, close,
                undo, redo, cut, copy, paste};
    // FilmCraft's engine/commands.rs and EffectCraft's cmd/{comp,file}.rs.
    // Ctrl+N creates a sequence or composition, not a new project.
    if (slug == "filmcraft")
        return {{"File", "New Sequence…", 'n'}, openProject, importFile, save, saveAs,
                {"File", "Export…", 'm'}, undo, redo, cut, copy, paste};
    if (slug == "effectcraft")
        return {{"File", "New Composition…", 'n'}, openProject, importFile, save, saveAs,
                undo, redo, cut, copy, paste};
    // LightCraft's menus/ui_commands.rs and cmd/{xmp,develop}.rs. Ctrl+Shift+S
    // creates a version and Ctrl+Shift+E sends work to PhotoCraft.
    if (slug == "lightcraft")
        return {{"File", "New Album…", 'n'}, {"File", "New Folder…", 'n', true},
                {"File", "Open Library…", 'o'}, {"File", "Import Photos…", 'i', true},
                {"File", "Save Metadata to File", 's'}, print, undo, redo,
                {"Edit", "Copy Edit Settings", 'c'}, {"Edit", "Paste Edit Settings", 'v'}};
    // DesignCraft's menus/ui_commands.rs and PdfCraft's engine/commands.rs.
    if (slug == "designcraft")
        return {create, open, {"File", "Place…", 'd'}, save, saveAs,
                {"File", "Export Page as PNG…", 'e'}, print, close, undo, redo, cut, copy, paste};
    if (slug == "pdfcraft")
        return {open, save, saveAs, print, {"File", "Document Properties…", 'd'}, close,
                undo, redo, {"Edit", "Find…", 'f'}};
    // AniCraft's cmds_file.rs and cmds_modify.rs.
    if (slug == "anicraft")
        return {{"File", "New", 'n'}, open, {"File", "Import to Stage…", 'r'}, save, saveAs,
                undo, redoY, cut, copy, {"Edit", "Paste in Center", 'v'},
                {"Edit", "Paste in Place", 'v', true}};
    // TextureCraft and MaterialCraft's ui-egui/src/menus.rs. TextureCraft
    // has a Save As row but no default shortcut for it.
    if (slug == "texturecraft")
        return {{"File", "New Project…", 'n'}, open, save, {"File", "Export Textures…", 'e', true},
                undo, redoY};
    if (slug == "materialcraft")
        return {{"File", "New Graph…", 'n'}, open, save, saveAs, {"File", "Export Outputs…", 'e', true},
                undo, redoY, cut, copy, paste};
    return {};
}

} // namespace luminux::artcraft
