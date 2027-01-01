// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "decoration/decoration_theme.h"
#include "ui/window_controls.h"

#include <array>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <string>
#include <string_view>
#include <unistd.h>

namespace cutefish::decoration {

// GTK clients with an embedded header bar need to keep their actual buttons,
// input regions and accessible actions. Draw just their faces using exactly
// the renderer used by DecorationNode. Nothing runs on the frame path.
inline void publishGtkControls(const Theme& theme)
{
    const char* location = std::getenv("LUMINUX_CAPTION_DIR");
    if (!location || std::string_view(location) != "/tmp/w/luminux-controls")
        return;
    const std::string root(location);
    const bool colored = theme.coloredWindowControls();
    const bool dark = theme.darkMode();
    const int variant = int(dark) + 2 * int(colored);
    static int previous = -1;
    if (variant == previous)
        return;

    // A session has at most four variants. Keep prior images alive for
    // already-open windows and switch sheets only after every PNG is ready.
    static std::array<std::string, 4> sheets;
    std::string& sheet = sheets[variant];
    if (sheet.empty()) {
        std::string dir = root + "/plates-XXXXXX";
        if (!mkdtemp(dir.data()))
            return;
        std::string css;
        for (const std::string action : {"close", "minimize", "maximize", "restore"}) {
            const std::string prefix = action == "restore" ? "window.maximized " : "";
            const std::string name = action == "restore" ? "maximize" : action;
            const auto selectors = [&](const std::string& state, const std::string& child = "") {
                return prefix + "windowcontrols > button." + name + state + child + ", " +
                       prefix + "headerbar button.titlebutton." + name + state + child;
            };
            // Maintain the toolkit's own target size, including touch and
            // large-text sizing. The 32px image includes the 5px shadow.
            css += selectors("") + " { background-color: transparent; background-repeat: no-repeat;"
                   " background-position: center; background-size: 32px 32px; border-color: transparent;"
                   " box-shadow: none; min-width: 26px; min-height: 26px; }\n";
            for (const std::string state : {"", ":backdrop", ":hover", ":active", ":disabled"}) {
                ui::window_controls::State button;
                button.artwork = action;
                button.dark = dark;
                button.colored = colored;
                button.enabled = state != ":disabled";
                button.active = state != ":backdrop";
                button.hovered = state == ":hover" || state == ":active";
                button.pressed = state == ":active";
                const std::string file = dir + "/" + action + state.substr(state.empty() ? 0 : 1) + ".png";
                const auto bitmap = ui::window_controls::render(button, 2.0);
                if (bitmap.isNull() || !bitmap.savePng(file))
                    return;
                css += selectors(state) + " { background-image: url(\"file://" + file + "\"); }\n";
            }
            css += selectors("", " > image") + " { opacity: 0; }\n";
        }
        sheet = dir + "/gtk.css";
        std::ofstream file(sheet);
        file << css;
        file.close();
        if (!file) {
            sheet.clear();
            return;
        }
    }
    const std::string stage = root + "/current.new";
    unlink(stage.c_str());
    if (symlink(sheet.c_str(), stage.c_str()) == 0 &&
        std::rename(stage.c_str(), (root + "/gtk.css").c_str()) == 0)
        previous = variant;
}
} // namespace cutefish::decoration
