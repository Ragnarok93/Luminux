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

# Verify post-swap pixels on this socket. Unlike a Wayland protocol trace,
# the result also catches an attached buffer full of zeros or stale pixels.
change("CMakeLists.txt", "cutefish_wayland_protocol(appmenu ",
       "cutefish_wayland_protocol(luminux-frame-check ${CMAKE_CURRENT_SOURCE_DIR}/protocols/luminux-frame-check.xml)\n"
       "cutefish_wayland_protocol(appmenu ")
change("CMakeLists.txt", "    ${appmenu_SOURCES}\n",
       "    ${luminux-frame-check_SOURCES}\n    ${appmenu_SOURCES}\n")
compositor_protocol = "src/wayland/protocols/wl_compositor.cpp"
change(compositor_protocol, '#include "wayland/protocols/wl_compositor.h"',
       '#include "wayland/protocols/wl_compositor.h"\n#include "wayland/protocols/luminux_frame_check.h"')
change(compositor_protocol, "    return wl_global_create(display, &wl_compositor_interface,",
       """    if (!wl_global_create(display, &luminux_frame_check_v1_interface, 1, nullptr, bindFrameCheck))
        return nullptr;
    return wl_global_create(display, &wl_compositor_interface,""")

shell = "src/core/compositor_shell.cpp"
# Upstream's headless mode is a test backend. It creates the dock but skips
# exporting /Dock. Settings then updates only its local controls. Publish the
# regular shell services on our private session bus. Keep the privileged
# capture, secret agent and clipboard history services out of this change.
change(shell, '''    if (!m_options.noDrm) {
        osd->registerService();
        dockService->registerService();
        clipboard->history().registerService();
        screenshot->registerService();
        secrets->start();
        notifications->registerServices();
        launchpadService->registerService();
        menuBarService->registerServices();
    }''', '''    if (environment.bus) {
        if (!dockService->registerService())
            CF_WARNING(cfWayland) << "Dock preferences are unavailable";
        menuBarService->registerServices();
        notifications->registerServices();
        launchpadService->registerService();
        osd->registerService();
    }
    if (!m_options.noDrm) {
        clipboard->history().registerService();
        screenshot->registerService();
        secrets->start();
    }''')
for action in ("Reboot", "Shutdown"):
    change("src/shell/menubar/menu_bar.cpp",
           f'        object->addMethod("request{action}", [this] {{ m_powerActions.request(PowerActions::{action}); }});',
           '')

# The Android bridge feeds InputManager's PC seat. In Command mode its
# positionalKey() swaps Alt and Meta, so physical Alt+Tab already arrives
# as Meta+Tab. Bind F4 with that same modifier. The PC shortcut table
# already has both bindings. Keep the normal, cancellable close request.
keys = "src/accelerators/"
for table, alt in (("kCommandAcceleratorData", "MetaDown"), ("kAcceleratorData", "AltDown")):
    start = f"inline constexpr auto {table} = std::to_array<AcceleratorData>({{"
    bindings = start
    if alt == "MetaDown":
        bindings += "\n        {true, XKB_KEY_F4, MetaDown, AcceleratorAction::CloseWindow},"
    # Defaults go through the regular shortcut resolver. User overrides,
    # application inhibition, and the lock screen rules still take priority.
    for letter, action in (("d", "ToggleShowDesktop"), ("e", "OpenFiles"), ("t", "OpenTerminal")):
        bindings += f"\n        {{true, XKB_KEY_{letter}, ControlDown | {alt}, AcceleratorAction::{action}}},"
    change(keys + "accelerator_table.h", start, bindings)

# Show Desktop already has a controller. Give Files and Terminal their own
# remappable actions. Resolve the terminal by desktop ID through the shell's
# application registry. Never treat the saved preference as a command.
change(keys + "accelerator_actions.h", "    KeyboardBrightnessUp,",
       "    KeyboardBrightnessUp,\n    OpenFiles,\n    OpenTerminal,")
change(keys + "accelerator_actions.cpp", "51> kActionNames", "53> kActionNames")
change(keys + "accelerator_actions.cpp", '        {AcceleratorAction::ToggleAppList, "toggle-app-list"},',
       '''        {AcceleratorAction::ToggleAppList, "toggle-app-list"},
        {AcceleratorAction::OpenFiles, "open-files"},
        {AcceleratorAction::OpenTerminal, "open-terminal"},''')
delegate = keys + "accelerator_delegate.h"
launch_callback = """    // Starts a command the way the shell starts applications; unset, custom
    // shortcuts run nothing.
    std::function<void(const std::vector<std::string> &command)> launchCommand;"""
change(delegate, launch_callback, "    std::function<void()> clipboardToggle;")
change(delegate, "    virtual ~AcceleratorDelegate() = default;",
       "    virtual ~AcceleratorDelegate() = default;\n    std::function<void()> openTerminal;\n" + launch_callback)
controller = keys + "accelerator_controller.cpp"
change(controller, "        return commands::canToggleShowDesktop(m_context);",
       """        return commands::canToggleShowDesktop(m_context);
    case AcceleratorAction::OpenFiles:
        return m_context.delegate && m_context.delegate->launchCommand;
    case AcceleratorAction::OpenTerminal:
        return m_context.delegate && m_context.delegate->openTerminal;""")
change(controller, "        commands::toggleShowDesktop(m_context);",
       """        commands::toggleShowDesktop(m_context);
        break;
    case AcceleratorAction::OpenFiles:
        m_context.delegate->launchCommand({"cutefish-filemanager"});
        break;
    case AcceleratorAction::OpenTerminal:
        m_context.delegate->openTerminal();""")
change(shell, '#include "shell/common/app_launcher.h"',
       '#include "shell/common/app_launcher.h"\n#include "shell/common/applications.h"\n#include "base/mime_apps.h"')
terminal_callback = """        m_acceleratorDelegate->openTerminal = [shell = m_shell.get()] {
            const auto preferred = base::mimeapps::defaultTerminal(base::mimeapps::userTerminalsListPath());
            if (!preferred.empty()) {
                for (const auto &entry : shell->applications().applications()) {
                    if (entry->exec.empty() || entry->terminal || base::mimeapps::listedId(*entry) != preferred)
                        continue;
                    const auto &categories = entry->categories;
                    if (std::find(categories.begin(), categories.end(), "TerminalEmulator") != categories.end()) {
                        shell->launcher().launch(*entry);
                        return;
                    }
                }
            }
            shell->launcher().launchCommand({"cutefish-terminal"}, {}, "cutefish-terminal");
        };"""
shortcut = "        m_acceleratorDelegate->launchCommand = [launcher = &m_shell->launcher()]("
change(shell, shortcut, terminal_callback + "\n" + shortcut)

# The nested session has no ClipboardHistory D-Bus service. Reach the
# existing Linux picker in process, like Launchpad. Never read Android's
# clipboard or publish the guest's history to other clients.
change(keys + "accelerator_delegate.cpp",
       '    call("org.cutefish.ClipboardHistory", "/ClipboardHistory", "toggle");',
       '''    if (clipboardToggle)
        clipboardToggle();
    else
        call("org.cutefish.ClipboardHistory", "/ClipboardHistory", "toggle");''')
change(shell, "        m_acceleratorDelegate->launchpadToggle = [launchpadService] { launchpadService->toggle(); };",
       """        m_acceleratorDelegate->launchpadToggle = [launchpadService] { launchpadService->toggle(); };
        if (m_options.noDrm)
            m_acceleratorDelegate->clipboardToggle = [clipboard] { clipboard->history().toggle(); };""")

# The virtual seat accepts keyboard layouts, shortcut conventions and repeat
# rates. Never share a guest layout with the host login manager.
change(shell, '''    } else if (!m_options.noDrm) {
        m_seat.setNumLock(m_keyboardSettings.numLock());''',
       '''    } else if (m_options.noDrm) {
        m_seat.setNumLock(m_keyboardSettings.numLock());
        m_keyboardSettings.registerService();
    } else {
        m_seat.setNumLock(m_keyboardSettings.numLock());''')
change(shell, '    if (!m_options.login && !m_options.noDrm)\n        m_keyboardSettings.setNumLock(',
       '    if (!m_options.login)\n        m_keyboardSettings.setNumLock(')
change(shell, '    if (!m_options.noDrm && !m_options.login)\n        m_deskPreferences =',
       '    if (!m_options.login)\n        m_deskPreferences =')

# Do not allow a malformed session-bus value to resize the dock beyond the
# native controls or select a nonexistent edge.
dock = "src/shell/dock/dock.cpp"
change(dock, '#include "shell/dock/dock.h"', '#include "shell/dock/dock.h"\n#include <algorithm>')
change(dock, 'm_settings.setDirection(DockSettings::Direction(direction));',
       'if (direction >= 0 && direction <= 2) m_settings.setDirection(DockSettings::Direction(direction));')
change(dock, 'm_settings.setVisibility(DockSettings::Visibility(visibility));',
       'if (visibility >= 0 && visibility <= 2) m_settings.setVisibility(DockSettings::Visibility(visibility));')
change(dock, 'm_settings.setIconSize(iconSize);', 'm_settings.setIconSize(std::clamp<int>(iconSize, 32, 128));')

change(shell, '#include "backend/headless/headless_backend.h"',
       '#include "backend/headless/headless_backend.h"\n#include "core/luminux_host.h"')
change(shell, '    m_headless =\n', '''    const auto size = backend::HeadlessBackend::outputSize();
    if (!luminux::connectHost(&m_inputManager, size.width(), size.height())) {
        CF_CRITICAL(cfWayland) << "Could not attach to the outer Wayland output";
        return false;
    }
    m_headless =
''')
# The inner socket and the compositor have separate renderer checks. Wait
# for the session's atomic client decision and use the same launcher as
# Terminal. Never pass compositor overrides straight to an application.
# Notification buttons launch outside ApplicationLauncher. Give file and
# folder handlers the same per-session graphics decision as a dock launch.
for target in ("folderOf(path)", "path"):
    change("src/shell/screenshot/capture_notifier.cpp",
           'base::Process::startDetached("xdg-open", {' + target + '});',
           'base::Process::startDetached("/tmp/luminux-client-env", {"xdg-open", ' + target + '});')
launcher = "src/shell/common/app_launcher.cpp"
change("src/shell/common/app_launcher.h", "    using Done = std::function<void(bool started)>;",
       """    static constexpr const char *clientLauncher = "/tmp/luminux-client-env";
    static constexpr const char *clientStatus = "/tmp/clients.status";
    static bool clientReady();
    using Done = std::function<void(bool started)>;""")
change(launcher, '#include <chrono>', '#include <chrono>\n#include <sys/stat.h>\n#include <unistd.h>')
change(launcher, "std::string ApplicationLauncher::newToken() const",
       """bool ApplicationLauncher::clientReady()
{
    struct stat info {};
    const auto valid = [&info](const char *path) {
        return ::lstat(path, &info) == 0 && S_ISREG(info.st_mode) && info.st_nlink == 1
                && info.st_uid == ::geteuid()
                && info.st_size > 0 && !(info.st_mode & (S_ISUID | S_ISGID | S_IWGRP | S_IWOTH));
    };
    return valid(clientStatus) && info.st_size <= 128 && ::access(clientStatus, R_OK) == 0
            && valid(clientLauncher) && ::access(clientLauncher, R_OK | X_OK) == 0;
}

std::string ApplicationLauncher::newToken() const""")
change(launcher, "    const std::vector<std::string> arguments(command.begin() + 1, command.end());",
       """    if (!ApplicationLauncher::clientReady() || command.front().front() == '-'
        || command.front().find('=') != std::string::npos)
        return false;
    std::vector<std::string> arguments;
    // Only redirect exact vendor commands. Never send another browser to a
    // 0.7.98 launcher, which understands Chromium only.
    const auto &exe = command.front();
    const std::string name = exe.rfind("/usr/bin/", 0) == 0 ? exe.substr(9) : exe;
    std::string id;
    if (name == "chromium" || exe == "/usr/lib/chromium/chromium")
        id = "chromium";
    else if (name == "brave-browser" || name == "brave-browser-stable"
             || exe == "/opt/brave.com/brave/brave-browser" || exe == "/opt/brave.com/brave/brave")
        id = "brave-browser";
    else if (name == "brave-browser-beta" || exe == "/opt/brave.com/brave-beta/brave-browser"
             || exe == "/opt/brave.com/brave-beta/brave")
        id = "brave-browser-beta";
    else if (name == "brave-browser-nightly" || exe == "/opt/brave.com/brave-nightly/brave-browser"
             || exe == "/opt/brave.com/brave-nightly/brave")
        id = "brave-browser-nightly";
    else if (name == "vivaldi" || name == "vivaldi-stable" || exe == "/opt/vivaldi/vivaldi"
             || exe == "/opt/vivaldi/vivaldi-bin")
        id = "vivaldi-stable";
    else if (name == "vivaldi-snapshot" || exe == "/opt/vivaldi-snapshot/vivaldi-snapshot"
             || exe == "/opt/vivaldi-snapshot/vivaldi-bin")
        id = "vivaldi-snapshot";
    const char *browser = id == "chromium" ? "/opt/luminux-cutefish/current/usr/bin/luminux-chromium"
                                            : "/opt/luminux-cutefish/current/usr/bin/luminux-browser";
    if (::access("/tmp/luminux-browser", X_OK) == 0)
        browser = "/tmp/luminux-browser";
    if ((name == "cutefish-settings" || exe == "/opt/luminux-cutefish/current/usr/bin/cutefish-settings")
        && ::access("/tmp/cutefish-settings", X_OK) == 0) {
        arguments.emplace_back("/tmp/cutefish-settings");
        arguments.insert(arguments.end(), command.begin() + 1, command.end());
    } else if ((name == "cutefish-filemanager" || exe == "/opt/luminux-cutefish/current/usr/bin/cutefish-filemanager")
        && ::access("/tmp/cutefish-filemanager", X_OK) == 0) {
        arguments.emplace_back("/tmp/cutefish-filemanager");
        arguments.insert(arguments.end(), command.begin() + 1, command.end());
    } else if ((name == "cutefish-system-monitor" || exe == "/opt/luminux-cutefish/current/usr/bin/cutefish-system-monitor")
        && ::access("/tmp/cutefish-system-monitor", X_OK) == 0) {
        arguments.emplace_back("/tmp/cutefish-system-monitor");
        arguments.insert(arguments.end(), command.begin() + 1, command.end());
    } else if ((name == "luminux-store" || exe == "/opt/luminux-cutefish/current/usr/bin/luminux-store")
        && ::access("/tmp/luminux-store", X_OK) == 0) {
        arguments.emplace_back("/tmp/luminux-store");
        arguments.insert(arguments.end(), command.begin() + 1, command.end());
    } else if (name == "reef" && ::access("/tmp/luminux-reef", X_OK) == 0) {
        // The bundle registry can still resolve the system handler even
        // when the chooser with the same desktop ID is visible in Launchpad.
        arguments.emplace_back("/tmp/luminux-reef");
        arguments.insert(arguments.end(), command.begin() + 1, command.end());
    } else if (!id.empty() && ::access(browser, X_OK) == 0) {
        arguments.emplace_back(browser);
        if (id != "chromium")
            arguments.emplace_back("--browser=" + id);
        arguments.insert(arguments.end(), command.begin() + 1, command.end());
    } else {
        arguments.insert(arguments.end(), command.begin(), command.end());
    }""")
change(launcher, "base::Process::startDetached(command.front(), arguments, workingDirectory, environment)",
       'base::Process::startDetached(ApplicationLauncher::clientLauncher, arguments, workingDirectory, environment)')
change(launcher, "    const std::vector<std::string> command = entry.commandForArguments(arguments);",
       """    if (!clientReady()) {
        if (done)
            done(false);
        return;
    }
    const std::vector<std::string> command = entry.commandForArguments(arguments);""")
change(launcher, "    if (command.empty() || command.front().empty()) {",
       "    if (!clientReady() || command.empty() || command.front().empty()) {")

# Notification links normally use the toolkit's implicit MIME fallback,
# which can skip both the user's first-open choice and the browser guard.
# Hand local URIs to Files first to preserve folder and executable handling.
change(launcher, "    base::mimeapps::openUri(uri, token, [uri, token](bool started) {",
       '''    if (!clientReady() || uri.empty() || uri.front() == '-')
        return;
    const auto colon = uri.find(':');
    if (colon != std::string::npos) {
        std::string scheme = uri.substr(0, colon);
        for (char &ch : scheme)
            if (ch >= 'A' && ch <= 'Z')
                ch += 'a' - 'A';
        if (scheme == "file") {
            startHere({"cutefish-filemanager", "file" + uri.substr(colon)}, {}, token);
            return;
        }
        if ((scheme == "http" || scheme == "https" || scheme == "mailto")
            && ::access("/tmp/luminux-defaults", X_OK) == 0) {
            startHere({"/tmp/luminux-defaults", "--open", uri}, {}, token);
            return;
        }
    }
    base::mimeapps::openUri(uri, token, [uri, token](bool started) {''')

# Launchpad, dock pins and TaskManager share this view of the registry. Keep
# desktop IDs, launch commands and the registry's own immutable entries intact.
# A new PNG digest changes the icon name in all three models, including windows
# that were already open when the Store finished rendering the artwork.
applications = "src/shell/common/applications"
change(applications + ".h", "#include <memory>", "#include <map>\n#include <memory>\n#include \"base/thread_pool.h\"")
change(applications + ".h", "    void scheduleIconReload();", '''    void scheduleIconReload();
    void loadStoreIcons();
    DesktopEntryPtr withStoreIcon(DesktopEntryPtr entry) const;
    std::map<std::string, std::string> m_storeIcons;
    std::map<std::string, DesktopEntryPtr> m_storeEntries;
    std::map<std::string, DesktopEntryPtr> m_storePrograms;
    std::map<std::string, DesktopEntryPtr> m_webFallbacks;
    std::unique_ptr<base::Timer> m_storeSync;
    base::FileWatch m_packageWatch;
    base::Job m_storeRead;''')
change(applications + ".cpp", "#include <filesystem>",
       '''#include <filesystem>
#include <cstdlib>
#include <string_view>
#include "shell/common/luminux_app_id.h"
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include "base/process.h"
#include "shell/common/file_thread.h"''')
# The toolkit ignores XDG_DATA_DIRS in this nested session. Read only the
# short, fixed Store fallbacks at startup. They never enter applications()
# (Launchpad), nor can a URL or arbitrary command become a relaunch target.
change(applications + ".cpp", "    update();\n    if (base::EventLoop *loop", '''    for (const auto *key : luminux_apps::webKeys) {
        const std::string id = std::string("luminux-coding-") + key;
        const std::string path = "/tmp/luminux-web/applications/" + id + ".desktop";
        const int fd = ::open(path.c_str(), O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC);
        if (fd < 0)
            continue;
        char contents[1024];
        struct stat st {};
        const auto size = ::fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_size > 0
                && st.st_size <= 1024 ? ::read(fd, contents, sizeof contents) : -1;
        ::close(fd);
        if (size <= 0 || size != st.st_size)
            continue;
        auto entry = base::DesktopEntry::parse(id, path, std::string(contents, size), "C");
        const std::string icon = id == "luminux-coding-freebuff-desktop" ? "freebuff" : key;
        if (!entry || !entry->noDisplay || entry->exec != std::string("/tmp/coding_tools.py web ") + key
            || entry->icon != "/tmp/coding-icons/" + icon + ".png")
            continue;
        auto copy = std::make_shared<base::DesktopEntry>(*entry);
        copy->noDisplay = false; // A saved dock pin must remain launchable.
        m_webFallbacks.emplace(id, copy);
    }
    update();
    if (base::EventLoop *loop''')
# The user registry can see a new launcher before dpkg marks its package
# installed. Coalesce both notifications. Do not start a new renderer on
# cache writes or keep Qt running between installations.
change(applications + ".cpp", "        m_iconReloadTimer = std::make_unique<base::Timer>(loop);",
       '''        if (std::getenv("LUMINUX_STORE_ICONS")) {
            m_storeSync = std::make_unique<base::Timer>(loop);
            m_storeSync->setSingleShot(true);
            m_storeSync->onTimeout = [] {
                base::Process::startDetached("/usr/bin/env",
                    {"-u", "LD_LIBRARY_PATH", "--", "/usr/bin/python3", "/tmp/luminux-store", "--sync-icons"});
            };
            m_packageWatch = base::FileWatch::directory("/var/lib/dpkg", [this](const std::string &name) {
                if (name.empty() || name == "status")
                    m_storeSync->start(std::chrono::milliseconds(600));
            }, loop);
            m_storeSync->start(std::chrono::milliseconds(300));
        }
        m_iconReloadTimer = std::make_unique<base::Timer>(loop);''')
change(applications + ".cpp", "    m_changed = m_registry.changed.connect([this] {",
       '''    m_changed = m_registry.changed.connect([this] {
        if (m_storeSync)
            m_storeSync->start(std::chrono::milliseconds(600));''')
change(applications + ".cpp", '''            ui::reloadThemeIcons();
            changed();
        };
        watchIconDirectories();''', '''            ui::reloadThemeIcons();
            loadStoreIcons();
        };
        watchIconDirectories();
        loadStoreIcons();''')
change(applications + ".cpp", '    watchTree(base::paths::dataHome() + "/icons", 3);',
       '''    addWatch("/tmp/luminux-icons");
    addWatch("/tmp/luminux-web");
    watchTree(base::paths::dataHome() + "/icons", 3);''')
change(applications + ".cpp", "void RegistryApplications::update()", '''void RegistryApplications::loadStoreIcons()
{
    m_storeRead = runOnFileThread([] {
        namespace fs = std::filesystem;
        std::map<std::string, std::string> icons;
        std::error_code error;
        constexpr auto root = "/tmp/luminux-icons";
        if (!fs::is_directory(fs::symlink_status(root, error)))
            return icons;
        for (fs::directory_iterator it(root, error), end; !error && it != end; it.increment(error)) {
            const std::string name = it->path().filename().string();
            // <64 hex digits>-<desktop ID>.png. Ignore staging files and links.
            if (name.size() <= 69 || name.find_first_not_of("0123456789abcdef") != 64
                || name[64] != '-' || !name.ends_with(".png"))
                continue;
            std::error_code statusError;
            if (fs::is_regular_file(it->symlink_status(statusError)))
                icons.emplace(name.substr(65, name.size() - 69), it->path().string());
        }
        // A per-session shortcut can appear before offscreen rendering
        // finishes. Replace only its temporary icon, never a personal one.
        for (const auto *key : luminux_apps::webKeys) {
            const std::string tile = std::string("/tmp/luminux-web/") + key + ".png";
            if (fs::is_regular_file(fs::symlink_status(tile, error)))
                icons.emplace(std::string("web:luminux-coding-") + key, tile);
        }
        return icons;
    }, [this](std::map<std::string, std::string> icons) {
        m_storeIcons = std::move(icons);
        update();
        changed();
    });
}

static bool storeLauncher(const base::DesktopEntry &entry)
{
    const std::string &id = entry.id;
    const std::string file = id + ".desktop";
    const std::string &path = entry.path;
    if (path == "/usr/share/applications/" + file
        || path == "/opt/luminux-cutefish/current/usr/share/applications/" + file)
        return true;
    // An identically named personal launcher must keep its own Icon key.
    // The Store checks the generated entries and links before publishing.
    if ((id == "cutefish-reef" && path == "/tmp/luminux-reef.desktop")
        || (id == "luminux-windows" && path == "/tmp/luminux-windows.desktop"))
        return true;
    return (id.starts_with("luminux-store-") || id.starts_with("luminux-coding-")
            || id == "cutefish-reef" || id == "luminux-windows")
           && path == base::paths::dataHome() + "/applications/" + file;
}

DesktopEntryPtr RegistryApplications::withStoreIcon(DesktopEntryPtr entry) const
{
    if (entry) {
        const auto it = m_storeEntries.find(entry->id);
        if (it != m_storeEntries.end() && it->second->path == entry->path)
            return it->second;
    }
    return entry;
}

void RegistryApplications::update()''')
change(applications + ".cpp", "    m_applications = m_registry.applications();", '''    m_applications = m_registry.applications();
    m_storeEntries.clear();
    m_storePrograms.clear();
    for (const auto &[id, fallback] : m_webFallbacks) {
        const auto icon = m_storeIcons.find("web:" + id);
        if (icon == m_storeIcons.end() || m_registry.byId(id))
            continue;
        auto copy = std::make_shared<base::DesktopEntry>(*fallback);
        copy->icon = icon->second;
        m_storeEntries.emplace(id, copy);
    }
    for (DesktopEntryPtr &entry : m_applications) {
        const auto icon = m_storeIcons.find(entry->id);
        if (icon == m_storeIcons.end() || entry->bundle || !storeLauncher(*entry))
            continue;
        auto copy = std::make_shared<base::DesktopEntry>(*entry);
        copy->icon = icon->second;
        entry = copy;
        m_storeEntries.emplace(entry->id, entry);

        // Offline apps all run a binary named "app". The registry can
        // otherwise group these under the Store that launched them.
        constexpr std::string_view offline = "luminux-store-";
        if (entry->id.starts_with(offline)) {
            const std::string program = base::paths::dataHome() + "/luminux-store/"
                                        + entry->id.substr(offline.size()) + "/app";
            m_storePrograms.emplace(program, entry);
        } else if (entry->id == "brave-browser") {
            m_storePrograms.emplace("/opt/brave.com/brave/brave", entry);
        }
    }''')
change(applications + ".cpp", "return id.empty() ? nullptr : m_registry.byId(id);",
       """if (id.empty())
        return nullptr;
    auto entry = m_registry.byId(id);
    if (!entry && id == luminux_apps::oldT3)
        entry = m_registry.byId(luminux_apps::t3);
    if (entry)
        return withStoreIcon(entry);
    const auto fallback = m_webFallbacks.find(id);
    return fallback == m_webFallbacks.end() ? nullptr : withStoreIcon(fallback->second);""")
change(applications + ".cpp", "return path.empty() ? nullptr : m_registry.byPath(path);",
       "return path.empty() ? nullptr : withStoreIcon(m_registry.byPath(path));")
change(applications + ".cpp",
       "    return m_registry.resolveWindow(appId, windowClass, executablePath, executableName);",
       '''    const auto it = m_storePrograms.find(executablePath);
    if (it != m_storePrograms.end() && it->second->id.starts_with("luminux-store-"))
        return it->second;
    if (auto entry = m_registry.resolveWindow(appId, windowClass, executablePath, executableName))
        return withStoreIcon(entry);
    return it == m_storePrograms.end() ? nullptr : it->second;''')

# Terminal always advertises "cutefish-terminal". Associate only the exact
# managed -e invocations with their installed dock entries. Use the command
# already read by ProcessCommand, without retaining arguments or changing
# the Wayland client ID, permissions, launch command or ordinary terminals.
process = "src/shell/common/process_info"
tasks = "src/shell/common/task_manager"
change(process + ".h", "    std::string name;", "    std::string name;\n    std::string codingEntry = {};")
for source in (process, tasks, "src/shell/dock/dock_model", "src/shell/launchpad/launchpad_model"):
    header = f'#include "{source[4:]}.h"'
    change(source + ".cpp", header, header + '\n#include "shell/common/luminux_app_id.h"')
change(process + ".cpp", "ProcessCommand processCommand(int64_t pid)", r'''static std::string codingTerminalEntry(std::string_view command)
{
    using namespace std::string_view_literals;
    constexpr auto prefix = "/opt/luminux-cutefish/current/usr/bin/cutefish-terminal\0-e\0"
                            "/usr/bin/python3\0/tmp/coding_tools.py\0"sv;
    if (!command.starts_with(prefix))
        return {};
    command.remove_prefix(prefix.size());
    if (command == "run\0codex\0login\0"sv)
        return "luminux-coding-codex";
    constexpr auto action = "terminal\0"sv;
    if (!command.starts_with(action) || !command.ends_with('\0'))
        return {};
    command.remove_prefix(action.size());
    if (command.empty())
        return {};
    command.remove_suffix(1);
    for (const auto *key : {"agy", "claude", "codex", "opencode", "freebuff"}) {
        if (command == key)
            return std::string("luminux-coding-") + key;
    }
    return {};
}

ProcessCommand processCommand(int64_t pid)''')
change(process + ".cpp", "    return {program, fileName(program)};",
       """    auto id = luminux_apps::firefoxEntry(arguments);
    if (id.empty())
        id = codingTerminalEntry(*cmdline);
    return {program, fileName(program), id};""")
change(tasks + ".h", "        std::string programName;", "        std::string programName;\n        std::string codingEntry;")
change(tasks + ".cpp", "    window.programName = command.name;",
       "    window.programName = command.name;\n    window.codingEntry = command.codingEntry;")
change(tasks + ".cpp", """    DesktopEntryPtr entry = window.appId.empty() && window.program.empty()
            ? nullptr
            : m_applications.resolveWindow(window.appId, window.appId, window.program, window.programName);""",
       """    DesktopEntryPtr entry;
    const auto idHint = luminux_apps::windowEntry(window.appId, window.codingEntry);
    if (!idHint.empty())
        entry = m_applications.byId(idHint);
    if (!entry && (!window.appId.empty() || !window.program.empty()))
        entry = m_applications.resolveWindow(window.appId, window.appId, window.program, window.programName);""")

# Resolve a fixed Firefox ID before the executable-based registry can
# classify every web app as Firefox. TaskManager drives menu titles, Dock,
# the minimized shelf and WindowManager's Alt+Tab application groups.
change(tasks + ".cpp", "    if (window.taskList && !window.appId.empty())",
       "    if (window.taskList && (!window.appId.empty() || window.claimedBy.starts_with(\"luminux-coding-\")))")
change(tasks + ".cpp", "    return m_applications.resolveWindow(appId, windowClass, command.program, command.name);",
       """    const auto idHint = luminux_apps::windowEntry(appId, command.codingEntry);
    if (!idHint.empty()) {
        if (const auto entry = m_applications.byId(idHint))
            return entry;
    }
    return m_applications.resolveWindow(appId, windowClass, command.program, command.name);""")
# Stock Alt+Tab consults the resolved entry only for bundles. Use the same
# icon and name as Dock even when Firefox advertised a generic app ID.
change(shell, "        if (!entry || !entry->bundle)\n            return std::nullopt;",
       """        if (!entry || (!entry->bundle && !entry->id.starts_with("luminux-coding-")))
            return std::nullopt;""")

# Retain the first saved position (including folder children) when old T3
# and T3 Web shortcuts coalesce. Leave a personal legacy launcher alone.
pins = "src/shell/dock/dock_model.cpp"
change(pins, "    for (const std::string &id : ids) {\n        const DesktopEntryPtr entry = m_applications.byId(id);",
       """    bool renamed = false;
    for (const std::string &savedId : ids) {
        const DesktopEntryPtr entry = m_applications.byId(savedId);
        const std::string &id = entry ? entry->id : savedId;
        renamed |= id != savedId;""")
change(pins, "    if (saved && size_t(added - 1) < saved->size())",
       "    if (saved && (renamed || size_t(added - 1) < saved->size()))")
change("src/shell/launchpad/launchpad_model.cpp", "    std::vector<LaunchpadItem> updated;",
       """    if (const auto t3 = byId.find(luminux_apps::t3); t3 != byId.end())
        byId.try_emplace(luminux_apps::oldT3, t3->second);
    std::vector<LaunchpadItem> updated;""")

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

# This menu belongs to the Luminux session. Replace the account picture and
# its coloured fallback together, leaving the upstream hit target, highlight,
# actions, keyboard navigation and menu placement intact.
def replace_section(path, start, end, replacement=""):
    source = Path(path).read_text()
    first = source.index(start)
    last = source.index(end, first + len(start))
    change(path, source[first:last], replacement)

view = "src/shell/menubar/app_menus_view.cpp"
header = "src/shell/menubar/app_menus_view.h"
replace_section(header, "namespace cutefish::accounts {", "namespace cutefish::ui {")
replace_section(header, "    // Empty shows the account", "\nprotected:")
change(header, "    std::unique_ptr<accounts::UserAccount> m_account;\n", "")
change(header, "    std::string m_userIcon;\n    ui::Color m_userColor;\n", "")
replace_section(view, "#include <pwd.h>", '#include "core/main_loop.h"')
replace_section(view, '#include "cutefish/accounts/account_picture.h"', '#include "shell/shell.h"')
change(view, '#include "ui/image_view.h"', '#include "ui/path.h"')
replace_section(view, "            m_disc = addChild<Disc>();", "        } else {")
change(view, "        if (m_avatar)\n", "        if (m_row.kind == AppMenusModel::Kind::User)\n")
replace_section(view, "    void setAvatar(", "    void updateLook()")
replace_section(view, "        if (m_avatar) {", "        if (m_label)")
replace_section(view, "    class Disc final", "    const AppMenusModel::Row m_row;")
replace_section(view, "    Disc *m_disc =", "};")
replace_section(view, "    if (const passwd *entry", "    rebuildEntries();")
replace_section(view, "void AppMenusView::setUserIcon(", "void AppMenusView::barChanged()")
change(view, """    if (!m_entries.empty())
        m_entries.front()->setAvatar(m_userIcon, m_userColor);
""", "")
change(view, "    void layout() override", """    void paint(ui::Painter &painter) override
    {
        BarItem::paint(painter);
        if (m_row.kind != AppMenusModel::Kind::User)
            return;

        // The two foreground paths of res/drawable/ic_luminux.xml. Crop
        // the launcher padding to a 32-unit square in the 48-unit viewport.
        static const ui::Path mark = [] {
            const auto point = [](double x, double y) {
                constexpr double scale = BarContext::kIconSize / 32.0;
                return ui::PointF{(x - 8) * scale, (y - 6) * scale};
            };
            ui::Path path;
            path.moveTo(point(18, 10));
            path.cubicTo(point(20, 10), point(22, 12), point(21, 15));
            path.lineTo(point(16, 30));
            path.lineTo(point(34, 30));
            path.quadTo(point(38, 30), point(36, 34));
            path.quadTo(point(35, 37), point(31, 37));
            path.lineTo(point(13, 37));
            path.quadTo(point(7, 37), point(10, 30));
            path.lineTo(point(15, 14));
            path.quadTo(point(16, 10), point(18, 10));
            path.close();
            path.moveTo(point(31, 8));
            path.quadTo(point(32, 16), point(40, 17));
            path.quadTo(point(32, 18), point(31, 26));
            path.quadTo(point(30, 18), point(22, 17));
            path.quadTo(point(30, 16), point(31, 8));
            path.close();
            return path;
        }();
        const auto bounds = centred({BarContext::kIconSize, BarContext::kIconSize});
        painter.save();
        painter.translate({bounds.x, bounds.y});
        // Keep both strokes white even over a bright wallpaper.
        painter.strokePath(mark, ui::Color{0, 0, 0, 100}, 1.5);
        painter.fillPath(mark, ui::Color::rgb(0xFFFFFF));
        painter.restore();
    }

    void layout() override""")

# Keep About, Settings and App Store in their usual positions. A nested
# session has no host power controls or login manager.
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
    menu.addItem(tr("Default Apps"), [shell] { shell->openSettings({"-m", "defaultapps"}); });
    menu.addSeparator();
    PowerActions *power = m_power;''')
# Only the initial defaults. Preserve existing Dock/Pinned preferences.
change("src/shell/dock/dock_model.cpp", '"cutefish-settings",     "cutefish-clock",',
       '"cutefish-settings",     "luminux-store",        "cutefish-clock",')

# Open the same Cutefish Settings pages from Control Center. Never fall
# through to a host picker, including on an older installation.
center = "src/shell/controlcenter/control_center_view.cpp"
change(center, '#include "shell/controlcenter/control_center_view.h"',
       '#include "shell/controlcenter/control_center_view.h"\n#include "base/process.h"\n#include "shell/common/app_launcher.h"')
for card, panel, old_handler, detail in [
    ("wireless", "wlan", "m_services.enableWireless(!m_wireless->isChecked());", "Wireless"),
    ("bluetooth", "bluetooth", "m_services.setBluetoothEnabled(!m_services.bluetoothEnabled());", "Bluetooth")
]:
    change(center, f'''    m_{card}->onClicked = [this] {{ {old_handler} }};
    m_{card}->setHasDetail(true);
    m_{card}->onDetail = [this] {{
        m_detailSource = m_{card};
        if (on{detail}Detail)
            on{detail}Detail();
    }};''', f'''    m_{card}->setHasDetail(true);
    m_{card}->onClicked = m_{card}->onDetail = [this] {{
        if (!cutefish::shell::ApplicationLauncher::clientReady()
            || cutefish::base::Process::startDetached(cutefish::shell::ApplicationLauncher::clientLauncher,
                {{"/tmp/cutefish-settings", "-m", "{panel}"}}, {{}}, {{}}) <= 0)
            m_{card}->setStatus(tr("Unavailable"));
    }};''')

change(center, '''    m_wireless->setChecked(m_services.wirelessHardwareEnabled() && m_services.wirelessEnabled());
    const std::string network = m_services.wirelessName();
    m_wireless->setStatus(!m_wireless->isChecked() ? tr("Off") : !network.empty() ? network : tr("On"));

    m_bluetooth->setChecked(m_services.bluetoothEnabled());
    m_bluetooth->setStatus(m_bluetooth->isChecked() ? tr("On") : tr("Off"));''',
       '''    m_wireless->setStatus(tr("Settings"));
    m_bluetooth->setStatus(tr("Settings"));''')
change(center, '''    const bool bluetooth = m_services.bluetoothAvailable();
    m_bluetooth->setVisible(bluetooth);
    if (m_separate) {
        m_wireless->setVisible(m_services.wirelessHardwareEnabled());
        m_ethernet->setVisible(false);
        return;
    }

    const NetworkDevices devices = m_services.networkDevices();
    const bool ethernet = devices.ethernet != NetworkDevices::Ethernet::NoCarrier;
    m_wireless->setVisible(devices.wifi);
    m_ethernet->setVisible(ethernet && !(devices.wifi && bluetooth));
    m_ethernet->setChecked(devices.ethernet == NetworkDevices::Ethernet::Connected);
    m_ethernet->setStatus(ethernetStatus(devices.ethernet));''',
       '''    m_wireless->setVisible(true);
    m_bluetooth->setVisible(true);
    m_ethernet->setVisible(false);
    if (m_separate)
        return;''')

# Never report the guest service's default "On" as the phone's sensor state.
for device in ("camera", "microphone"):
    change(center,
           f"m_{device}->onClicked = [this] {{ m_services.set{device.title()}Enabled(!m_{device}->isChecked()); }};",
           f"""m_{device}->onClicked = [this] {{
        if (!cutefish::shell::ApplicationLauncher::clientReady()
            || cutefish::base::Process::startDetached(cutefish::shell::ApplicationLauncher::clientLauncher,
                {{"/tmp/cutefish-settings", "-m", "privacy"}}, {{}}, {{}}) <= 0)
            m_{device}->setStatus(tr("Unavailable"));
    }};""")
    change(center,
           f'''    m_{device}->setChecked(m_services.{device}Enabled());
    m_{device}->setStatus(m_{device}->isChecked() ? tr("On") : tr("Off"));''',
           f'    m_{device}->setStatus(tr("No access"));')

# The nested session has neither the phone's UPower service nor a system
# bus controlling its power profiles. Feed Cutefish's existing Battery
# control, icons, percentage preference and popover from the session copy.
bar = "src/shell/menubar/"
panel = "src/shell/controlcenter/"


def replace_section(path, begin, end, replacement):
    source = Path(path).read_text()
    if source.count(begin) != 1 or source.count(end) != 1:
        raise ValueError(f"Unexpected battery source in {path}")
    change(path, source[source.index(begin):source.index(end)], replacement)


change(bar + "menu_bar.cpp", '''    , m_battery(std::make_unique<Battery>(std::make_shared<upower::BatteryStatus>(sessionBus, systemBus),
                                          m_settingsPath))''',
       '''    , m_battery(std::make_unique<Battery>(m_settingsPath))''')
change(bar + "menu_bar.cpp", '''    m_battery->followService(sessionBus, [sessionBus, systemBus] {
        return std::make_shared<upower::BatteryStatus>(sessionBus, systemBus);
    });''', '')
replace_section("src/auth/auth_status.cpp", '    base::dbus::Connection *sessionBus = login',
                '    m_powerProfiles = std::make_unique<powerprofiles::PowerProfiles>',
                '''    (void)login;
    base::dbus::Connection *systemBus = base::dbus::Connection::system(core::mainLoop());
    m_batteryStatus = std::make_unique<shell::Battery>(preferencesFile("shell"));
''')
for unit in (bar + "menu_bar.cpp", panel + "session_services.cpp", "src/auth/auth_status.cpp"):
    change(unit, '#include "cutefish/upower/battery_status.h"', '')

replace_section(bar + "battery.h", '#include <functional>', 'namespace cutefish::shell {',
                '''#include <string>

#include "base/file_watcher.h"
#include "base/signal.h"
#include "base/thread_pool.h"
#include "base/timer.h"

''')
replace_section(bar + "battery.h", '    Battery(std::shared_ptr', '    static std::string iconSource(',
                '''    explicit Battery(std::string path);
    ~Battery();

    struct Reading {
        int percent = -1;
        int state = 0;
        bool operator==(const Reading &) const = default;
        bool available() const { return percent >= 0; }
        bool charging() const { return state == 2; }
        std::string description() const;
    };
    struct Levels {
        Reading phone;
        Reading dock;
        bool operator==(const Levels &) const = default;
    };
    const Levels &levels() const { return m_levels; }
    bool isAvailable() const { return m_levels.phone.available() || m_levels.dock.available(); }
    bool onBattery() const { return m_levels.phone.state == 1; }
    int chargePercent() const { return m_levels.phone.percent; }
''')
replace_section(bar + "battery.h", '    void subscribe();', '    std::string m_path;',
                '''    void readLevels();
    Levels m_levels;
    base::Job m_read;
    base::Timer m_refresh;
    base::FileWatch m_watch;
''')
change(bar + "battery.h", '    std::vector<base::Subscription> m_subscriptions;', '')
change(bar + "battery.h", 'bool m_showPercentage = false;', 'bool m_showPercentage = true;')
replace_section(bar + "battery.cpp", '#include "base/settings.h"', '    m_load = runOnFileThread(',
                r'''#include <charconv>
#include <chrono>
#include <fcntl.h>
#include <string_view>
#include <sys/stat.h>
#include <unistd.h>

#include "base/i18n.h"
#include "base/settings.h"
#include "shell/common/file_thread.h"

namespace cutefish::shell {

// v1 phone-percent phone-state dock-percent dock-state. A missing source
// uses -1. Never retain a previous charge after a detach or bad record.
static Battery::Levels sessionLevels()
{
    const int fd = open("/tmp/luminux-battery", O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0)
        return {};
    char line[32];
    struct stat info {};
    const bool valid = fstat(fd, &info) == 0 && S_ISREG(info.st_mode)
            && info.st_size > 3 && info.st_size < static_cast<off_t>(sizeof line)
            && read(fd, line, sizeof line) == info.st_size;
    close(fd);
    if (!valid || std::string_view(line, 3) != "v1 ")
        return {};
    const char *pos = line + 3;
    const char *end = line + info.st_size;
    const auto field = [&](int &out, int min, int max, char separator) {
        const auto [next, error] = std::from_chars(pos, end, out);
        if (error != std::errc{} || next == end || *next != separator || out < min || out > max)
            return false;
        pos = next + 1;
        return true;
    };
    Battery::Levels value;
    if (!field(value.phone.percent, -1, 100, ' ') || !field(value.phone.state, 0, 4, ' ')
        || !field(value.dock.percent, -1, 100, ' ') || !field(value.dock.state, 0, 4, '\n') || pos != end)
        return {};
    return value;
}

void Battery::readLevels()
{
    m_read = runOnFileThread([] { return sessionLevels(); }, [this](Levels value) {
        if (m_levels == value)
            return;
        m_levels = value;
        changed();
    });
}

std::string Battery::Reading::description() const
{
    using cutefish::i18n::tr;
    if (!available())
        return tr("Unavailable");
    const std::string level = std::to_string(percent) + "%";
    switch (state) {
    case 1: return level + " · " + tr("Discharging");
    case 2: return level + " · " + tr("Charging");
    case 3: return level + " · " + tr("Fully charged");
    case 4: return level + " · " + tr("Not charging");
    default: return level;
    }
}

Battery::Battery(std::string path)
    : m_path(std::move(path))
{
    // The Android writer replaces the inode. Watch the session directory
    // instead, and coalesce a burst without polling on the rendering path.
    m_refresh.onTimeout = [this] { readLevels(); };
    m_watch = base::FileWatch::directory("/tmp", [this](const std::string &name) {
        if ((name.empty() || name == "luminux-battery") && !m_refresh.isActive())
            m_refresh.start(std::chrono::milliseconds(50));
    });
    m_refresh.setSingleShot(m_watch.isActive());
    if (!m_watch.isActive())
        m_refresh.start(std::chrono::milliseconds(3000));
    readLevels();

''')
change(bar + "battery.cpp", 'boolValue("MenuBar/BatteryPercentage", false)',
       'boolValue("MenuBar/BatteryPercentage", true)')
replace_section(bar + "battery.cpp", 'void Battery::subscribe()', 'std::string Battery::iconSource(int percent', '')

# Keep a single clickable status item. Two readings use two native icons
# with explicit device labels, even when percentages have been switched off.
change(bar + "status_icon.h", '    BarLabel *m_text = nullptr;', '''    BarLabel *m_text = nullptr;
    BarIcon *m_dockIcon = nullptr;
    BarLabel *m_dockLabel = nullptr;
    std::string m_dockSource;''')
change(bar + "status_icon.cpp", '#include <cmath>', '#include <cmath>\n#include "base/i18n.h"')
replace_section(bar + "status_icon.cpp", '    setVisible(battery.isAvailable());', 'void StatusIcon::showNetwork(',
                '''    using cutefish::i18n::tr;
    const auto &[phone, dock] = battery.levels();
    const bool both = phone.available() && dock.available();
    setVisible(battery.isAvailable());
    if (!battery.isAvailable())
        return;
    const auto label = [percentage](const Battery::Reading &reading, std::string name) {
        if (percentage) {
            if (!name.empty())
                name += " ";
            name += std::to_string(reading.percent) + "%";
        }
        return name;
    };
    if (both && !m_dockIcon) {
        m_dockIcon = m_content->addChild<BarIcon>();
        m_dockIcon->setLayoutHints(m_icon->layoutHints());
        m_dockLabel = m_content->addChild<BarLabel>();
    }
    if (m_dockIcon) {
        m_dockIcon->setVisible(both);
        m_dockLabel->setVisible(both);
        if (both) {
            m_dockSource = Battery::iconSource(dock.percent, !dock.charging());
            m_dockLabel->setText(label(dock, tr("Dock")));
        }
    }
    const auto &first = phone.available() ? phone : dock;
    std::string icon = Battery::iconSource(first.percent, !first.charging(), powerSaver);
    icon.resize(icon.size() - 4);
    setIconName(icon);
    setLabel(label(first, both ? tr("Phone") : phone.available() ? "" : tr("Dock")));
    updateLook();
    updateContent();
}

''')
change(bar + "status_icon.cpp", '    m_text->setDropShadow(light);',
       '''    m_text->setDropShadow(light);
    if (m_dockIcon && m_dockIcon->isVisible()) {
        const char *variant = light ? "menubar/dark/" : "menubar/light/";
        m_dockIcon->setSource(shellDataFile(variant + m_dockSource));
        m_dockIcon->setColor(bar()->textColor());
        m_dockIcon->setDropShadow(light);
        m_dockLabel->setTextColor(bar()->textColor());
        m_dockLabel->setDropShadow(light);
    }''')
change(bar + "menu_bar_window.cpp", '        menu.setItemChecked(percentage, battery.showPercentage());',
       '''        menu.setItemChecked(percentage, battery.showPercentage());
        menu.addItem(tr("Menu Bar Settings…"), [shell = m_shell] { shell->openSettings({"-m", "menubar"}); });''')

# StatusPanelView already tracks the battery's changed signal. Use its two
# wrapping lines for the actual sources and keep power controls on Android.
change(panel + "control_center_services.h", '    virtual std::string batteryStatus() const = 0;',
       '''    virtual std::string batteryStatus() const = 0;
    virtual std::string dockBatteryStatus() const { return {}; }''')
change(panel + "session_services.cpp", '    std::string batteryStatus() const override { return m_menuBar.battery().statusString(); }',
       '''    std::string batteryStatus() const override { return m_menuBar.battery().levels().phone.description(); }
    std::string dockBatteryStatus() const override
    {
        const auto &dock = m_menuBar.battery().levels().dock;
        return dock.available() ? dock.description() : std::string();
    }''')
change(panel + "status_panels.cpp", 'tr("Battery Settings"), "battery"', 'tr("Power Settings"), "power"')
change(panel + "status_panels.cpp", 'setTitles(tr("Battery"), tr("Battery Settings"));',
       'setTitles(tr("Battery"), tr("Power Settings"));')
replace_section(panel + "status_panels.cpp", '    setTitleDetail(std::to_string(services.chargePercent())', '    const std::string current = services.powerProfile();',
                '''    m_source->setText(std::string(tr("Phone")) + "  " + services.batteryStatus());
    const auto dock = services.dockBatteryStatus();
    m_state->setText(std::string(tr("Lapdock")) + "  " + dock);
    m_state->setVisible(!dock.empty());
    m_profiles.clear();
''')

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

# Reuse the same toolkit and icon lookup as the running nested compositor.
# GTK clients with their own embedded controls read the current sheet on open.
controls = "src/decoration/theme_preferences.cpp"
Path("src/decoration/luminux_controls.h").write_bytes(Path(__file__).with_name("cutefish-controls.h").read_bytes())
Path("src/decoration/cutefish-controls-css.h").write_bytes(Path(__file__).with_name("cutefish-controls-css.h").read_bytes())
change(controls, '#include "decoration/decoration_theme.h"',
       '#include "decoration/decoration_theme.h"\n#include "decoration/luminux_controls.h"')
for setter in ("setColoredWindowControls(colored)", "setDarkMode(dark)"):
    change(controls, "    m_theme." + setter + ";", "    m_theme." + setter + ";\n    publishGtkControls(m_theme);")
