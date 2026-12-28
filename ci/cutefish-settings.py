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


# Neither BlueZ nor NetworkManager owns the phone's radios. Keep the original
# sidebar positions, search, command-line names and D-Bus page routing. Skip
# the Linux hardware watchers, which would otherwise hide these two pages.
adapt("window/pagelist.cpp", "            const auto it = registrations().find(page.id);",
      """            if (page.id == "wlan" || page.id == "bluetooth" || page.id == "vpn" || page.id == "hotspot") {
                const auto panel = page.id == "wlan" ? luminux_android::wifi :
                                   page.id == "bluetooth" ? luminux_android::bluetooth :
                                   page.id == "vpn" ? luminux_android::vpn : luminux_android::hotspot;
                page.initiallyAvailable = true;
                page.create = [panel, title = page.title](SettingsWindow& window) {
                    auto result = std::make_unique<Page>(window, cutefish::i18n::tr(title.c_str()));
                    luminux::addPanel(*result, panel);
                    return result;
                };
                continue;
            }
            const auto it = registrations().find(page.id);""")

adapt("pages/privacy/privacypage.cpp", "content()->addChild<DeviceAccess>(dbus::Connection::system());",
      "luminux::addPanel(*this, luminux_android::privacy);")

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
