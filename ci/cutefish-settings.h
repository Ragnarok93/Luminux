// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "luminux_request.h"
#include "base/i18n.h"
#include "base/process.h"
#include <cstdlib>
#include <string_view>
#include "widgets/card.h"
#include "widgets/listrow.h"
#include "widgets/rowicon.h"
#include "widgets/sections.h"
#include "window/page.h"
#include "window/pagelist.h"

namespace settings::luminux {

inline void addPanel(Page& page, luminux_android::Panel panel)
{
    using cutefish::i18n::tr;
    auto* section = page.content()->addChild<Section>(tr("Android"));
    section->setLayoutHints({.fillWidth = true});
    auto* card = section->addChild<Card>(Card::Style::List);
    auto* action = card->addChild<NavigationItem>(tr(panel.label));
    action->setName(std::string("android:") + panel.page);
    action->setMinimumRowHeight(48);
    if (const auto* info = findPage(panel.page))
        action->setLeading<RowIcon>(info->icon, info->iconColor);
    auto* note = section->addChild<Footnote>(tr(panel.description));
    action->onClicked = [note, panel] {
        note->setText(luminux_android::requestPanel(panel)
                ? tr("Confirm in Luminux on your Android device. Return to Luminux to resume the desktop.")
                : tr("Could not reach Luminux. Open Settings on your Android device."));
    };
}

inline void addUpdates(Page& page)
{
    using cutefish::i18n::tr;
    auto* section = page.content()->addChild<Section>(tr("App Store"));
    section->setLayoutHints({.fillWidth = true});
    const auto* enabled = std::getenv("LUMINUX_CATALOG_INSTALL");
    if (!enabled || std::string_view(enabled) != "1") {
        section->addChild<Footnote>(tr("Use the package manager in Terminal to update this installation."));
        return;
    }
    auto* card = section->addChild<Card>(Card::Style::List);
    auto* action = card->addChild<NavigationItem>(tr("Open Updates in App Store"));
    action->setMinimumRowHeight(48);
    auto* note = section->addChild<Footnote>(
        tr("Check for Debian updates and manage automatic updates. Update Luminux on Android to get new desktop builds."));
    action->onClicked = [note] {
        if (cutefish::base::Process::startDetached("/tmp/luminux-store", {"--updates"}, {}, {}) <= 0)
            note->setText(tr("Could not open App Store. Open it from the dock and choose Updates."));
    };
}

} // namespace settings::luminux
