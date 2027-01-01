// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-app-id.h"
#include <cassert>

int main()
{
    using namespace luminux_apps;
    for (const auto *key : {"chatgpt", "claude-desktop", "antigravity", "freebuff-desktop",
                            "deepseek", "gemini", "grok", "perplexity", "t3"}) {
        const auto id = std::string("luminux-coding-") + key;
        std::vector<std::string> args {"/usr/bin/firefox-esr", "--name", id, "--class", id,
                                       "--profile", "/home/example/private", "--new-window", "https://example.org/"};
        assert(firefoxEntry(args) == id);
        assert(windowEntry(id, {}) == id);
        assert(windowEntry(id + ".desktop", {}) == id);
        assert(windowEntry("firefox-esr", firefoxEntry(args)) == id);
        assert(windowEntry({}, firefoxEntry(args)) == id);
        assert(windowEntry("unrelated", firefoxEntry(args)).empty());
        args[4] = "firefox";
        assert(firefoxEntry(args).empty());
        args[4] = id;
        args[0] = "/tmp/firefox-esr";
        assert(firefoxEntry(args).empty());
    }
    assert(windowEntry(oldT3, {}) == t3);
    assert(windowEntry(t3, "luminux-coding-chatgpt") == t3);
    assert(windowEntry("cutefish-terminal", "luminux-coding-codex") == "luminux-coding-codex");
    assert(windowEntry("firefox", {}).empty());
    assert(windowEntry("luminux-coding-../chatgpt", {}).empty());
    assert(windowEntry("luminux-coding-gemini-extra", {}).empty());
    assert(firefoxEntry({"/usr/bin/firefox-esr", "--new-window", "https://example.org/"}).empty());
}
