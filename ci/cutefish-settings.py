#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Show live device status and scoped controls within the pinned Cutefish pages."""
from pathlib import Path


def adapt(path, anchor, replacement):
    target = Path("src") / path
    source = target.read_text()
    include = '#include "window/pagelist.h"'
    if source.count(anchor) != 1 or source.count(include) != 1:
        raise ValueError(f"Unexpected Cutefish Settings source in {path}")
    feature = {
        "window/pagelist.cpp": "#define LUMINUX_DEVICE_PANEL\n",
        "pages/sound/soundpage.cpp": "#define LUMINUX_SOUND_PAGE\n",
        "pages/display/displaypage.cpp": "#define LUMINUX_DISPLAY_PAGE\n",
    }.get(path, "")
    source = source.replace(include, include + '\n' + feature + '#include "luminux_android.h"')
    target.write_text(source.replace(anchor, replacement))


# Android owns the radios, physical input devices, clock and power manager.
# Keep native page routing and search, but skip the guest hardware watchers
# for these pages. Battery and fingerprint are covered by Power and Users.
adapt("window/pagelist.cpp", "            const auto it = registrations().find(page.id);",
      """            const auto* desktop = std::getenv("XDG_CURRENT_DESKTOP");
            if (desktop && std::string_view(desktop) == "LXQt:labwc" &&
                    (page.id == "dock" || page.id == "menubar" ||
                     page.id == "notifications")) {
                page.create = [title = page.title](SettingsWindow& window) {
                    using cutefish::i18n::tr;
                    auto result = std::make_unique<Page>(window, tr(title.c_str()));
                    result->content()->addChild<NoteCard>(tr(
                        "This session uses the LXQt panel. To use these controls, enable "
                        "Native Cutefish shell and dock in Luminux the next time you start the desktop."));
                    return result;
                };
                continue;
            }
            if (page.id == "softwareupdate") {
                page.create = [title = page.title](SettingsWindow& window) {
                    auto result = std::make_unique<Page>(window, cutefish::i18n::tr(title.c_str()));
                    luminux::addUpdates(*result);
                    return result;
                };
                continue;
            }
            for (auto panel : {luminux_android::wifi, luminux_android::bluetooth, luminux_android::vpn,
                               luminux_android::hotspot, luminux_android::security, luminux_android::power,
                               luminux_android::mouse, luminux_android::touchpad, luminux_android::touchscreen}) {
                if (page.id != panel.page)
                    continue;
                page.initiallyAvailable = true;
                page.create = [panel, title = page.title](SettingsWindow& window) {
                    auto result = std::make_unique<Page>(window, cutefish::i18n::tr(title.c_str()));
                    luminux::addPanel(*result, panel);
                    return result;
                };
                break;
            }
            if (page.create)
                continue;
            const auto it = registrations().find(page.id);""")

adapt("pages/privacy/privacypage.cpp", "content()->addChild<DeviceAccess>(dbus::Connection::system());",
      "luminux::addPanel(*this, luminux_android::privacy);")

# A nested desktop has no hostnamed or BlueZ authority. Keep the Linux
# host name visible for diagnostics without presenting a failed rename.
adapt("pages/about/aboutpage.cpp",
      """        Card* card = content()->addChild<Card>(Card::Style::List);
        ListRow* nameRow = card->addChild<ListRow>(tr("Device name"));
        nameRow->setInteractive(false);
        m_nameRow = nameRow;
        m_name = nameRow->addContent<TextField>();""",
      """        luminux::addPanel(*this, luminux_android::device);
        Card* card = content()->addChild<Card>(Card::Style::List);
        ListRow* nameRow = card->addChild<ListRow>(tr("Linux host name"));
        nameRow->setInteractive(false);
        m_nameRow = nameRow;
        m_name = nameRow->addContent<TextField>();
        m_name->setEnabled(false);""")

adapt("pages/datetime/datetimepage.cpp", "note->setVisible(!m_time.canNtp());",
      """note->setVisible(false);
        m_autoSync->setVisible(false);
        m_timeZone->setVisible(false);
        luminux::addPanel(*this, luminux_android::clock);""")
adapt("pages/keyboard/keyboardpage.cpp", 'Section* inputMethods = content()->addChild<Section>(tr("Input method"));',
      """luminux::addPanel(*this, luminux_android::keyboard);
        Section* inputMethods = content()->addChild<Section>(tr("Input method"));""")

def change(path, anchor, replacement):
    target = Path("src") / path
    source = target.read_text()
    if source.count(anchor) != 1:
        raise ValueError(f"Unexpected Cutefish Settings source in {path}")
    target.write_text(source.replace(anchor, replacement))


# Android reports the host battery outside the guest's UPower service.
# Keep this switch usable after removing the icon from the menu bar.
change("pages/menubar/menubarpage.cpp", "        if (!page->watchAvailability)",
       '        if (pageId == "battery" || !page->watchAvailability)')
change("window/pagelist.cpp", 'trNoop("energy, performance, power saving, sleep, turn off display")',
       'trNoop("battery, lapdock, charging, energy, thermal, battery saver, performance, power saving, sleep, turn off display")')
change("window/pagelist.cpp", 'trNoop("VPN, proxy, hotspot, tethering, internet")',
       'trNoop("VPN, IKEv2, proxy, hotspot, tethering, internet, data saver, metered")')
change("window/pagelist.cpp", 'trNoop("audio, volume, speakers, headphones, microphone, input, output")',
       'trNoop("audio, volume, speakers, headphones, microphone, input, output, haptics, touch sounds, mute")')
change("window/pagelist.cpp", 'trNoop("monitor, screen, resolution, refresh rate, scaling, brightness, rotation")',
       'trNoop("monitor, screen, resolution, refresh rate, scaling, brightness, rotation, timeout, keep awake")')

# The Debian guest uses the private PulseAudio sink, without PipeWire.
adapt("pages/sound/soundpage.cpp", "return std::make_unique<SoundPage>(window);",
      "return std::make_unique<luminux::PulsePage>(window);")
change("pages/sound/page.cmake", "target_link_libraries(settings-core PUBLIC Cutefish::AudioClient)",
       "target_link_libraries(settings-core PUBLIC Cutefish::AudioClient pulse)")

# Preserve output and night-light controls if a service actually offers them.
adapt("pages/display/displaypage.cpp", "m_screens = content()->addChild<ColumnLayout>();",
      """luminux::addPanel(*this, luminux_android::screen);
        content()->addChild<luminux::Workspace>();
        m_screens = content()->addChild<ColumnLayout>();""")
change("pages/display/displaypage.cpp",
       "m_screen.loaded() && (!m_screen.available() || !m_screen.error().empty())",
       "m_screen.loaded() && m_screen.available() && !m_screen.error().empty()")
change("pages/privacy/privacypage.cpp",
       "Computer control is managed by the Cutefish compositor, which is not running.",
       "Luminux does not grant desktop apps unattended control of your screen, keyboard or mouse.")
change("pages/keyboard/keyboardpage.cpp",
       "Input methods can only be selected in a Cutefish Wayland session.",
       "The desktop uses the connected keyboard or the phone’s input method.")
change("pages/shortcuts/shortcutsmodel.cpp",
       '        {"toggle-app-list", kGeneral, trNoop("Open Apps")},',
       '''        {"toggle-app-list", kGeneral, trNoop("Open Apps")},
        {"open-terminal", kGeneral, trNoop("Open Terminal")},
        {"open-files", kGeneral, trNoop("Open Files")},''')
change("pages/shortcuts/shortcutsmodel.cpp",
       '        {"window-cycle-snap-right", kWindows, trNoop("Snap the window to the right")},',
       '''        {"window-cycle-snap-right", kWindows, trNoop("Snap the window to the right")},
        {"window-snap-top-left", kWindows, trNoop("Snap the window to the top left")},
        {"window-snap-top-right", kWindows, trNoop("Snap the window to the top right")},
        {"window-snap-bottom-left", kWindows, trNoop("Snap the window to the bottom left")},
        {"window-snap-bottom-right", kWindows, trNoop("Snap the window to the bottom right")},''')

adapt("pages/network/networkpage.cpp", "Card* card = content()->addChild<Card>(Card::Style::List);",
      """luminux::addPanel(*this, luminux_android::internet);
        Card* card = content()->addChild<Card>(Card::Style::List);""")

# Use the same XDG location that Files calls Photos. If disabled or unavailable
# the native chooser falls back to Home. Resolve only for de-duplication: the
# nightly symlink and the relocated data root can point to the same pictures.
wallpaper = "pages/wallpaper/wallpaperpage.cpp"
change(wallpaper, '#include "ui/file_chooser.h"', '#include "ui/file_chooser.h"\n#include "base/paths.h"')
change(wallpaper, '        m_chooser->setTitle(tr("Add wallpaper"));',
       '''        m_chooser->setTitle(tr("Add wallpaper"));
        m_chooser->setCurrentFolder(base::paths::userDirectory(base::paths::UserDirectory::Pictures));''')
change(wallpaper, '        m_chooser->setTitle(tr("Add Wallpaper Folder"));',
       '''        m_chooser->setTitle(tr("Add Wallpaper Folder"));
        m_chooser->setCurrentFolder(base::paths::userDirectory(base::paths::UserDirectory::Pictures));''')
change("pages/wallpaper/wallpapers.cpp",
       '''        if (std::find(unique.begin(), unique.end(), path) == unique.end())
            unique.push_back(std::move(path));''',
       '''        if (std::none_of(unique.begin(), unique.end(), [&path](const auto& other) {
                std::error_code error;
                return path == other || fs::equivalent(path, other, error);
            }))
            unique.push_back(std::move(path));''')

# Android's tethering settings work independently of NetworkManager.
network = Path("src/pages/network/networkpage.cpp")
source = network.read_text()
check = "m_hotspot->setVisible(!m_enabled.isReady() || m_handler.hotspotCapable());"
if source.count(check) != 1:
    raise ValueError("Unexpected hotspot availability condition")
network.write_text(source.replace(check, "m_hotspot->setVisible(true);"))

# Keep the native General > Default Apps page and registry/file watchers. A
# category-wide assignment would silently overwrite individual choices made
# in Files (e.g. choosing an image viewer used to change every SVG as well).
# Generate the model and the rows from the same exact types.
groups = {
    "Applications": [
        ("Browser", "Web browser", "x-scheme-handler/https"),
        ("Email", "Email client", "x-scheme-handler/mailto"),
        ("Terminal", "Terminal", ""),
    ],
    "Documents": [
        ("TextEditor", "Plain text", "text/plain"),
        ("Pdf", "PDF", "application/pdf"),
        ("Csv", "CSV", "text/csv"),
        ("Word", "Word (.docx)", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("Excel", "Excel (.xlsx)", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Slides", "PowerPoint (.pptx)", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
        ("Odt", "OpenDocument (.odt)", "application/vnd.oasis.opendocument.text"),
    ],
    "Images": [
        ("ImageViewer", "JPEG", "image/jpeg"),
        ("Png", "PNG", "image/png"),
        ("Svg", "SVG", "image/svg+xml"),
        ("WebP", "WebP", "image/webp"),
    ],
    "Audio and video": [
        ("MusicPlayer", "MP3", "audio/mpeg"),
        ("Flac", "FLAC", "audio/flac"),
        ("VideoPlayer", "MP4", "video/mp4"),
        ("Mkv", "Matroska (.mkv)", "video/x-matroska"),
    ],
}
types = [item for group in groups.values() for item in group]
model = "pages/defaultapps/defaultapplications"
page = "pages/defaultapps/defaultappspage.cpp"


def replace_block(path, start, end, value):
    source = (Path("src") / path).read_text()
    if source.count(start) != 1 or source.count(end) != 1:
        raise ValueError(f"Unexpected Default Apps source in {path}")
    change(path, source[source.index(start):source.index(end)], value)


replace_block(model + ".h", "        Browser,", "        KindCount,",
              "".join(f"        {key},\n" for key, _, _ in types))
change(model + ".h", "    void setDefault(Kind kind, int index);",
       "    bool setDefault(Kind kind, int index);")
change(model + ".h", "    std::vector<std::string> textTypes(const Application& editor) const;", "")
change(model + ".h", "    int m_defaults[KindCount] = {-1, -1, -1, -1, -1, -1, -1};",
       "    int m_defaults[KindCount] = {};")
change(model + ".cpp", '#include "base/mime_database.h"',
       '#include "base/mime_database.h"\n#include "base/paths.h"\n#include "base/process.h"')
replace_block(model + ".cpp", "// Applications differ", "DefaultApplications::DefaultApplications()",
              "static constexpr const char* types[DefaultApplications::KindCount] = {\n"
              + "".join(f'    "{mime}",\n' for _, _, mime in types) + "};\n\n")
change(model + ".cpp", "    ApplicationRegistry& registry = ApplicationRegistry::instance();",
       """    std::fill(std::begin(m_defaults), std::end(m_defaults), -1);
    ApplicationRegistry& registry = ApplicationRegistry::instance();""")

replace_block(model + ".cpp", "    for (const auto& entry : ApplicationRegistry", "} // namespace settings",
              '''    auto& registry = ApplicationRegistry::instance();
    const std::vector<std::string> userLists{m_files.userList};
    // chosenApplication excludes automatic MIME recommendations. Keep
    // the HTTPS preference set by the Store in older Luminux sessions.
    std::string chosen[KindCount];
    for (int kind = 0; kind < KindCount; ++kind)
        chosen[kind] = kind == Terminal ? mimeapps::defaultTerminal(m_files.terminalsList)
                                        : mimeapps::chosenApplication(userLists, types[kind]);
    if (chosen[Browser].empty())
        chosen[Browser] = mimeapps::chosenApplication(userLists, "x-scheme-handler/http");
    for (const auto& entry : registry.applications()) {
        // Files dispatches an installed desktop ID, never a raw bundle
        // path or an arbitrary command from the preference file.
        if (entry->terminal || entry->bundle)
            continue;
        const auto command = entry->command();
        if (command.empty() || paths::findExecutable(command.front()).empty()
                || contains(command, "--no-sandbox"))
            continue;
        const std::string id = mimeapps::listedId(*entry);
        auto supported = entry->mimeTypes;
        for (auto& type : supported) {
            if (!type.ends_with("/*") && !type.starts_with("x-scheme-handler/")) {
                const auto canonical = mime::canonicalName(type);
                if (!canonical.empty())
                    type = canonical;
            }
        }
        for (int kind = 0; kind < KindCount; ++kind) {
            const std::string type = types[kind];
            const bool terminal = kind == Terminal;
            const bool current = !chosen[kind].empty() && chosen[kind] == (terminal ? id : entry->path);
            if (terminal) {
                if (!contains(entry->categories, "TerminalEmulator"))
                    continue;
            } else if (kind == Browser) {
                // Keep the same system-browser boundary as provider logins.
                if (!entry->path.starts_with("/usr/share/applications/")
                        || !contains(entry->categories, "WebBrowser")
                        || !contains(entry->mimeTypes, type)
                        || !contains(entry->mimeTypes, "x-scheme-handler/http"))
                    continue;
            } else if (!current && !contains(supported, type)) {
                if (!contains(supported, type.substr(0, type.find('/')) + "/*"))
                    continue;
            }
            if (current)
                m_defaults[kind] = int(m_lists[kind].size());
            m_lists[kind].push_back({entry->path, id, entry->name, entry->icon, entry->mimeTypes});
        }
    }
    if (m_defaults[Terminal] < 0) {
        // Ctrl+Alt+T uses Cutefish Terminal when the preference is absent
        // or its program was removed.
        const auto& terminals = m_lists[Terminal];
        for (size_t i = 0; i < terminals.size(); ++i)
            if (terminals[i].fileName == "cutefish-terminal.desktop")
                m_defaults[Terminal] = int(i);
    }
    changed.emit();
}

bool DefaultApplications::setDefault(Kind kind, int index)
{
    const auto& list = m_lists[kind];
    std::vector<std::string> targets{types[kind]};
    if (kind == Browser)
        targets = {"x-scheme-handler/https", "x-scheme-handler/http", "text/html"};
    if (index == -1 && kind != Terminal) {
        targets.insert(targets.begin(), "--reset");
        // The session helper preserves other associations. FileWatch will
        // refresh this page after its atomic save, just as for Open With.
        return Process::startDetached("/tmp/luminux-defaults", targets, {}, {}) > 0;
    }
    if (index < 0 || index >= int(list.size()))
        return false;
    const std::string id = list[size_t(index)].fileName;
    bool saved = true;
    if (kind == Terminal) {
        saved = mimeapps::setDefaultTerminal(m_files.terminalsList, id);
    } else {
        for (const auto& type : targets)
            if (!mimeapps::setDefault(m_files.userList, type, id))
                saved = false;
    }
    load();
    return saved;
}

''')

change("window/pagelist.cpp", 'trNoop("web browser, email client, terminal")',
       'trNoop("web browser, email client, terminal, file types, open with, PDF, text, images, music, video")')
change(page, '#include "widgets/card.h"',
       '#include "widgets/card.h"\n#include "widgets/sections.h"\n#include "base/process.h"')
replace_block(page, "        Card* card = content()->", "        m_subscription =",
              '''        using Apps = DefaultApplications;
        auto section = [this](const char* title) {
            auto* group = content()->addChild<Section>(title);
            return group->addChild<Card>(Card::Style::List);
        };
        auto add = [this](Card* card, Apps::Kind kind, const char* title) {
            auto* row = card->addChild<ComboRow>(title);
            row->setMinimumRowHeight(48);
            row->control()->onActivated = [this, kind](int index) {
                if (!m_applications.setDefault(kind, index - (kind == Apps::Terminal ? 0 : 1))) {
                    update();
                    m_hint->setText(tr("Could not save all defaults. Check your Home folder and try again."));
                }
            };
            m_rows[size_t(kind)] = row;
        };
        Card* card;
''' + "".join(
                  f'        card = section(tr("{title}"));\n'
                  + "".join(f'        add(card, Apps::{key}, tr("{label}"));\n' for key, label, _ in rows)
                  + ('''        auto* more = card->addChild<NavigationItem>(tr("Choose by file type…"));
        more->setMinimumRowHeight(48);
        m_hint = content()->addChild<Footnote>(tr("With “Ask first”, you can pick an app when you open a file or link."));
        more->onClicked = [this] {
            if (cutefish::base::Process::startDetached("/tmp/luminux-defaults", {"--settings"}, {}, {}) <= 0)
                m_hint->setText(tr("Could not open file types. Restart the desktop and try again."));
        };
''' if title == "Applications" else "") for title, rows in groups.items()))
change(page, "            for (const auto& application : list)",
       '''            const bool terminal = kind == DefaultApplications::Terminal;
            if (!terminal)
                items.push_back({tr("Ask first"), {}});
            for (const auto& application : list)''')
change(page, '''            box->setCurrentIndex(index >= 0 ? index : (list.empty() ? -1 : 0));
            box->setDisplayText(list.empty() ? std::optional<std::string>(tr("None")) : std::nullopt);''',
       '''            box->setCurrentIndex(index + (terminal ? 0 : 1));
            box->setDisplayText(list.empty() ? std::optional<std::string>(tr("No matching app")) : std::nullopt);''')
change(page, "    DefaultApplications m_applications;",
       "    Footnote* m_hint = nullptr;\n    DefaultApplications m_applications;")

# Cutefish discovers page sources in src/pages before CMake configures its
# settings-ui target. Leave the LXQt panel's navigation unchanged.
integration = Path("src/pages/integration")
integration.mkdir()
(integration / "integration.cpp").write_bytes(
    Path(__file__).with_name("cutefish-settings-integration.cpp").read_bytes())
# Add a searchable Menu Bar subpage without reordering existing sidebar pages.
about_anchor = '    add({.id = "about", .name = "about",'
change("window/pagelist.cpp", about_anchor,
       '''    if (const auto* socket = std::getenv("WAYLAND_DISPLAY");
            socket && std::string_view(socket) == "cutefish-0" && ::geteuid() != 0)
        add({.id = "integration", .name = "integration", .title = trNoop("App Integration"),
             .icon = "defaultapps.svg", .iconColor = Color::rgb(0x418CFF),
             .keywords = trNoop("applications, global menus, menu bar, compatibility, restore"),
             .parentId = "menubar"});
''' + about_anchor)
menu_anchor = '        Section* controls = content()->addChild<Section>(tr("Menu Bar Controls"));'
change("pages/menubar/menubarpage.cpp", menu_anchor,
       '''        if (const auto* info = findPage("integration")) {
            auto* menus = appearance->addChild<NavigationItem>(tr(info->title.c_str()));
            menus->setName("menubar:integration");
            menus->setMinimumRowHeight(48);
            menus->onClicked = [&window] { window.pushPage("integration"); };
        }

''' + menu_anchor)
