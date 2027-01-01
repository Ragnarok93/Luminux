// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <string>

namespace cutefish::decoration {

// Shared by the compositor and the Debian GTK parser regression test.
template<class Render>
std::string controlStyles(const std::string& dir, Render render)
{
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
            const std::string file = dir + "/" + action + state.substr(state.empty() ? 0 : 1) + ".png";
            if (!render(action, state, file))
                return {};
            css += selectors(state) + " { background-image: url(\"file://" + file + "\"); }\n";
        }
        css += selectors("", " > image") + " { opacity: 0; }\n";
    }
    return css;
}
} // namespace cutefish::decoration
