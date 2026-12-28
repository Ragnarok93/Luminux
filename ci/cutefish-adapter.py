#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add Luminux's private parent Wayland surface to the no-DRM backend."""
from pathlib import Path

def change(path, old, new):
    target = Path(path)
    text = target.read_text()
    if text.count(old) != 1:
        raise ValueError(f"Unexpected Cutefish source in {path}")
    target.write_text(text.replace(old, new))

shell = "src/core/compositor_shell.cpp"
change(shell, '#include "backend/headless/headless_backend.h"',
       '#include "backend/headless/headless_backend.h"\n#include "core/luminux_host.h"')
change(shell, '    m_headless =\n', '''    const auto size = backend::HeadlessBackend::outputSize();
    if (!luminux::connectHost(&m_inputManager, size.width(), size.height())) {
        CF_CRITICAL(cfWayland) << "Could not attach to the outer Wayland output";
        return false;
    }
    m_headless =
''')
# Direct dock and Launchpad children inherit the compositor environment.
# The inner socket has shared memory only. Keep renderer overrides in the
# shell, just as for Terminal in desktop.sh. Pass the original argv without
# interpreting .desktop data as shell commands or env assignments.
launcher = "src/shell/common/app_launcher.cpp"
change(launcher, "    const std::vector<std::string> arguments(command.begin() + 1, command.end());",
       """    if (command.front().find('=') != std::string::npos)
        return false;
    std::vector<std::string> arguments{
        "-u", "LUMINUX_REQUIRE_ZINK", "-u", "NODEVICE_SELECT", "-u", "GALLIUM_DRIVER",
        "-u", "MESA_LOADER_DRIVER_OVERRIDE", "-u", "LIBGL_KOPPER_DRI2",
        "--", "LIBGL_ALWAYS_SOFTWARE=1"};
    arguments.insert(arguments.end(), command.begin(), command.end());""")
change(launcher, "base::Process::startDetached(command.front(), arguments, workingDirectory, environment)",
       'base::Process::startDetached("/usr/bin/env", arguments, workingDirectory, environment)')

# The stock settings shortcut skips the app launcher, leaking compositor
# renderer overrides into Settings. Use the same guest launch path as the
# dock for the user menu and for shortcuts to individual settings pages.
change("src/shell/shell.cpp", '''    const std::string token = m_environment.createActivationToken ? m_environment.createActivationToken()
                                                                  : std::string();
    ApplicationLauncher::startDetached("cutefish-settings", arguments,
                                       token.empty() ? std::vector<std::string>()
                                                     : std::vector<std::string> {"XDG_ACTIVATION_TOKEN=" + token});''',
       '''    std::vector<std::string> command {"cutefish-settings"};
    command.insert(command.end(), arguments.begin(), arguments.end());
    launcher().launchCommand(command, {}, "cutefish-settings");''')

# Keep About and Log out in their usual positions. A nested session has no
# host power controls or login manager. Keep the menu independent of them.
menu = "src/shell/menubar/app_menus_model.cpp"
change(menu, '#include "shell/shell.h"',
       '#include "shell/shell.h"\n#include "shell/common/app_launcher.h"')
change(menu, '''    menu.addItem(tr("Settings"), [shell] { shell->openSettings(); });
    menu.addSeparator();
    PowerActions *power = m_power;
    menu.addItem(tr("Suspend"), [power] {
        if (power)
            power->suspend();
    });
    menu.addItem(tr("Restart"), [power] {
        if (power)
            power->request(PowerActions::Reboot);
    });
    menu.addItem(tr("Shutdown"), [power] {
        if (power)
            power->request(PowerActions::Shutdown);
    });
    menu.addSeparator();
    menu.addItem(tr("Lock screen"), [power] {
        if (power)
            power->lockScreen();
    });''',
       '''    menu.addItem(tr("Settings"), [shell] { shell->openSettings({"-m", "appearance"}); });
    menu.addItem(tr("App Store"), [shell] {
        shell->launcher().launchCommand({"luminux-store"}, {}, "luminux-store");
    });
    menu.addSeparator();
    PowerActions *power = m_power;''')
# Only the initial defaults. Preserve existing Dock/Pinned preferences.
change("src/shell/dock/dock_model.cpp", '"cutefish-settings",     "cutefish-clock",',
       '"cutefish-settings",     "luminux-store",        "cutefish-clock",')

# PowerActions::confirm() dispatches logout only after the native alert.
# Stop this compositor's event loop. Luminux owns teardown of its guest.
power = "src/shell/menubar/power_actions.cpp"
change(power, '#include "base/logging.h"',
       '#include "base/logging.h"\n#include "base/event_loop.h"\n#include "core/main_loop.h"')
change(power, '    callSession("logout");',
       '''    if (auto *loop = core::mainLoop())
        loop->quit(0);''')
change("src/shell/controlcenter/power_dialog.cpp",
       "Every application is asked to quit first, so you can save your work.",
       "Save your work before logging out. This will close all apps in this desktop.")

# Keep the source size stable during parent output changes. The viewporter
# scales the parent surface and the input adapter reverses that transform.
backend = "src/backend/headless/headless_backend"
change(backend + ".h", "static base::Size outputSize() { return base::Size(1920, 1080); }",
       """static base::Size outputSize();
    int refreshRate() const { return m_refreshRate; }""")
change(backend + ".h", "    base::Timer m_clock;", """    base::Timer m_clock;
    int m_refreshRate = 60;""")
change(backend + ".h", "a 60 Hz timer", "the session refresh timer")
change(backend + ".cpp", "namespace cutefish::backend {", r'''#include <chrono>
#include <cstdlib>
#include <fcntl.h>
#include <string_view>
#include <sys/stat.h>
#include <unistd.h>
namespace cutefish::backend {

static int parseRate(std::string_view value, int fallback)
{
    if (value.empty() || value.size() > 3 || value.front() == '0')
        return fallback;
    int rate = 0;
    for (char c : value) {
        if (c < '0' || c > '9')
            return fallback;
        rate = rate * 10 + (c - '0');
    }
    return rate <= 500 ? rate : fallback;
}

static int sessionRate(int current)
{
    // The guest's /tmp is private to this session. The mode controller
    // atomically replaces this file only after the parent accepts a change.
    const int fd = open("/tmp/cutefish.rate", O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0)
        return current;
    struct stat info{};
    char data[4];
    int rate = current;
    if (fstat(fd, &info) == 0 && S_ISREG(info.st_mode) && info.st_size >= 2 && info.st_size <= 4
        && read(fd, data, info.st_size) == info.st_size && data[info.st_size - 1] == '\n')
        rate = parseRate(std::string_view(data, info.st_size - 1), current);
    close(fd);
    return rate;
}

static std::chrono::nanoseconds period(int rate)
{
    // Cutefish's base::Timer uses absolute CLOCK_MONOTONIC deadlines and
    // skips missed expiries. Keep its sub-millisecond precision at 90/120 Hz.
    return std::chrono::nanoseconds((1'000'000'000LL + rate / 2) / rate);
}

base::Size HeadlessBackend::outputSize()
{
    const char *value = std::getenv("LUMINUX_GEOMETRY");
    const std::string_view geometry = value ? value : "";
    if (geometry == "1920x1080") return base::Size(1920, 1080);
    if (geometry == "1600x900") return base::Size(1600, 900);
    return base::Size(1280, 720);
}
''')
change(backend + ".cpp", "    primary->refreshMilliHz = 60000;", """    if (const char *value = std::getenv("LUMINUX_REFRESH"))
        m_refreshRate = parseRate(value, 60);
    primary->refreshMilliHz = m_refreshRate * 1000;""")
change(backend + ".cpp", "    m_clock.onTimeout = [this] {", """    using Clock = std::chrono::steady_clock;
    static constexpr auto pollInterval = std::chrono::milliseconds(500);
    m_clock.onTimeout = [this, nextCheck = Clock::now() + pollInterval]() mutable {
        const auto now = Clock::now();
        if (now >= nextCheck) {
            nextCheck = now + pollInterval;
            const int rate = sessionRate(m_refreshRate);
            if (rate != m_refreshRate) {
                m_refreshRate = rate;
                m_clock.start(period(rate));
            }
        }""")
change(backend + ".cpp", "std::chrono::milliseconds(16)", "period(m_refreshRate)")
change(shell, "        m_sessionController.notifyFramePresented();",
       """        const int milliHz = m_headless->refreshRate() * 1000;
        if (m_outputModel.refreshMilliHz != milliHz) {
            for (auto *model : outputModels())
                model->refreshMilliHz = milliHz;
            applyScale(); // Rebroadcast wl_output.mode to connected clients.
        }
        m_sessionController.notifyFramePresented();""")
with Path("CMakeLists.txt").open("a") as cmake:
    cmake.write("""
target_sources(cutefish-compositor PRIVATE src/core/luminux_host.cpp)
target_link_libraries(cutefish-compositor PRIVATE PkgConfig::WaylandCaptureClient PkgConfig::GlesV2)
set_source_files_properties(src/core/luminux_host.cpp PROPERTIES COMPILE_OPTIONS "-O3")
""")
