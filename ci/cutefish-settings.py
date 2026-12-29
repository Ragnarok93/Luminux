#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind the pinned Cutefish pages to Luminux's private Android settings requests."""
from pathlib import Path


def adapt(path, anchor, replacement):
    target = Path("src") / path
    source = target.read_text()
    include = '#include "window/pagelist.h"'
    if source.count(anchor) != 1 or source.count(include) != 1:
        raise ValueError(f"Unexpected Cutefish Settings source in {path}")
    feature = {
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
                    if (std::string_view(panel.page) == "power")
                        luminux::addPanel(*result, luminux_android::screen);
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
        luminux::addPanel(*this, luminux_android::ime);
        Section* inputMethods = content()->addChild<Section>(tr("Input method"));""")

def change(path, anchor, replacement):
    target = Path("src") / path
    source = target.read_text()
    if source.count(anchor) != 1:
        raise ValueError(f"Unexpected Cutefish Settings source in {path}")
    target.write_text(source.replace(anchor, replacement))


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
       "Use the Android on-screen keyboard settings above to choose your input method.")
change("pages/shortcuts/shortcutsmodel.cpp",
       '        {"toggle-app-list", kGeneral, trNoop("Open Apps")},',
       '''        {"toggle-app-list", kGeneral, trNoop("Open Apps")},
        {"open-terminal", kGeneral, trNoop("Open Terminal")},
        {"open-files", kGeneral, trNoop("Open Files")},''')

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
