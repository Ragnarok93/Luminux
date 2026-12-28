// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "luminux_request.h"
#include "base/i18n.h"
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

} // namespace settings::luminux
