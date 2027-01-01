// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <string>
#include <string_view>
#include <vector>

namespace luminux_apps {

inline constexpr auto t3 = "luminux-coding-t3";
inline constexpr auto oldT3 = "luminux-coding-t3-web";

inline constexpr const char *webKeys[] = {
    "chatgpt", "claude-desktop", "antigravity", "freebuff-desktop",
    "deepseek", "gemini", "grok", "perplexity"
};

// Match only the desktop IDs emitted by the web app launcher. Never use a
// page title, URL, arbitrary Firefox profile name or process ID as an app ID.
inline std::string webId(std::string_view id)
{
    constexpr std::string_view prefix = "luminux-coding-";
    if (!id.starts_with(prefix))
        return {};
    if (id.ends_with(".desktop"))
        id.remove_suffix(8);
    if (id == oldT3 || id == t3)
        return t3;
    for (const auto *key : webKeys) {
        if (id.substr(prefix.size()) == key)
            return std::string(id);
    }
    return {};
}

// Some Firefox builds publish their ordinary app ID despite --name. Read
// just the fixed prefix of our launch, and retain only a validated ID.
inline std::string firefoxEntry(const std::vector<std::string> &args)
{
    if (args.size() < 7 || (args[0] != "/usr/bin/firefox-esr"
            && args[0] != "/usr/lib/firefox-esr/firefox-esr" && args[0] != "/usr/lib/firefox-esr/firefox")
        || args[1] != "--name" || args[3] != "--class" || args[2] != args[4]
        || args[5] != "--profile" || !args[6].starts_with('/'))
        return {};
    return webId(args[2]);
}

inline std::string windowEntry(const std::string &appId, const std::string &processEntry)
{
    // A per-window ID takes precedence even for a shared browser process.
    if (auto id = webId(appId); !id.empty())
        return id;
    if (appId == "cutefish-terminal")
        return processEntry;
    if (appId.empty() || appId == "firefox" || appId == "firefox-esr"
        || appId == "org.mozilla.firefox" || appId == "org.mozilla.firefox-esr")
        return webId(processEntry);
    return {};
}

} // namespace luminux_apps
