// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "decoration/decoration_theme.h"
#include "ui/window_controls.h"
#include "cutefish-controls-css.h"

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
        const auto css = controlStyles(dir, [=](const std::string& action, const std::string& state,
                                               const std::string& file) {
            ui::window_controls::State button;
            button.artwork = action;
            button.dark = dark;
            button.colored = colored;
            button.enabled = state != ":disabled";
            button.active = state != ":backdrop";
            button.hovered = state == ":hover" || state == ":active";
            button.pressed = state == ":active";
            const auto bitmap = ui::window_controls::render(button, 2.0);
            return !bitmap.isNull() && bitmap.savePng(file);
        });
        if (css.empty())
            return;
        // Desktop theme managers may append GTK 4 imports through the
        // user stylesheet link. GTK 3 cannot parse those extra rules.
        // Share the images, but keep its private provider independent.
        for (const char* name : {"/gtk3.css", "/gtk4.css"}) {
            std::ofstream file(dir + name);
            file << css;
            file.close();
            if (!file)
                return;
        }
        sheet = dir;
    }
    const std::string stage = root + "/current.new";
    unlink(stage.c_str());
    if (symlink(sheet.c_str(), stage.c_str()) == 0 &&
        std::rename(stage.c_str(), (root + "/current").c_str()) == 0)
        previous = variant;
}
} // namespace cutefish::decoration
