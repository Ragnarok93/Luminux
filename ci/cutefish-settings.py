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
    source = source.replace(include, include + '\n#include "luminux_android.h"')
    target.write_text(source.replace(anchor, replacement))


# Android owns the radios, physical input devices, clock and power manager.
# Keep native page routing and search, but skip the guest hardware watchers
# for these pages. Battery and fingerprint are covered by Power and Users.
adapt("window/pagelist.cpp", "            const auto it = registrations().find(page.id);",
      """            if (page.id == "softwareupdate") {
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

adapt("pages/datetime/datetimepage.cpp", "note->setVisible(!m_time.canNtp());",
      """note->setVisible(false);
        m_autoSync->setVisible(false);
        m_timeZone->setVisible(false);
        luminux::addPanel(*this, luminux_android::clock);""")
adapt("pages/keyboard/keyboardpage.cpp", 'Section* inputMethods = content()->addChild<Section>(tr("Input method"));',
      """luminux::addPanel(*this, luminux_android::keyboard);
        luminux::addPanel(*this, luminux_android::ime);
        Section* inputMethods = content()->addChild<Section>(tr("Input method"));""")

# Preserve guest-specific settings alongside the corresponding host actions.
for name, panel, first in [
    ("network", "internet", "Card* card = content()->addChild<Card>(Card::Style::List);"),
    ("sound", "audio", "m_connecting = content()->addChild<Card>();"),
    ("display", "screen", "m_screens = content()->addChild<ColumnLayout>();"),
]:
    adapt(f"pages/{name}/{name}page.cpp", first,
          f"luminux::addPanel(*this, luminux_android::{panel});\n        {first}")

# Android's tethering settings work independently of NetworkManager.
network = Path("src/pages/network/networkpage.cpp")
source = network.read_text()
check = "m_hotspot->setVisible(!m_enabled.isReady() || m_handler.hotspotCapable());"
if source.count(check) != 1:
    raise ValueError("Unexpected hotspot availability condition")
network.write_text(source.replace(check, "m_hotspot->setVisible(true);"))
