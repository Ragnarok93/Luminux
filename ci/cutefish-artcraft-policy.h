// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <cerrno>
#include <cstdint>
#include <string>
#include <string_view>
#include <sys/stat.h>

namespace luminux::artcraft {

// Match stable Wayland IDs from the ARM64 release packages. A document title
// or an arbitrary desktop file named "PhotoCraft" is not an app identity.
struct Target {
    uint64_t id;
    int64_t pid;
    std::string appId;

    bool operator==(const Target &) const = default;

    std::string_view slug() const
    {
        if (!id || pid <= 0)
            return {};
        if (appId == "MaterialCraft") // 0.5.0
            return "materialcraft";
        constexpr std::string_view prefix = "ai.storyteller.";
        if (!appId.starts_with(prefix))
            return {};
        return std::string_view(appId).substr(prefix.size());
    }

    // Called only after actions(slug()) accepts a known package. Compare file
    // identity rather than readlink text, which can be host-relative in PRoot.
    bool matchesExecutable(const std::string &packagePath) const
    {
        struct stat installed{}, process{};
        if (stat(packagePath.c_str(), &installed) || !S_ISREG(installed.st_mode))
            return false;
        if (stat(("/proc/" + std::to_string(pid) + "/exe").c_str(), &process))
            return errno == EACCES || errno == EPERM; // restricted guest procfs
        return installed.st_dev == process.st_dev && installed.st_ino == process.st_ino;
    }

    // The task switcher can keep showing a parent while a sheet owns focus.
    // Check the real activation and keyboard targets again at delivery time.
    template<class Manager>
    bool active(Manager &manager) const
    {
        auto *window = manager.activation()->activeWindow();
        return window && manager.allowsActivation()
            && window->id() == id && window->processId() == pid && window->applicationId() == appId
            && !window->isShellWindow() && !window->isPopup() && !window->isModal()
            && !window->transientParent() && window->isVisible() && window->isResponsive()
            && manager.activation()->activatableFor(window) == window
            && window->rootSurface();
    }

    template<class Manager>
    bool focused(Manager &manager) const
    {
        auto *seat = manager.seat();
        if (!active(manager) || !seat || manager.keyboardGrab()
            || !manager.popupGrabs().empty() || seat->focusIsBorrowed())
            return false;
        auto *surface = manager.activation()->activeWindow()->rootSurface();
        const auto modifiers = seat->clientXkbTracker()->modifiers();
        return seat->focusedSurface() == surface && seat->allowsFocus(surface)
            && !modifiers.depressed && !modifiers.latched;
    }
};

} // namespace luminux::artcraft
