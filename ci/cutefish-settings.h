// SPDX-License-Identifier: GPL-3.0-or-later
// Luminux additions to Cutefish Settings. The guest never requests an
// arbitrary Android intent or needs access to the phone's system bus.
#pragma once

#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "base/i18n.h"
#include "widgets/card.h"
#include "widgets/listrow.h"
#include "widgets/rowicon.h"
#include "widgets/sections.h"
#include "window/page.h"
#include "window/pagelist.h"

namespace settings::luminux {

struct Panel {
    const char* page;
    const char* request;
    const char* label;
    const char* description;
};

inline constexpr Panel wifi{
    "wlan", "/tmp/luminux-wifi.request", "Open Wi-Fi settings",
    "Choose a Wi-Fi network or enter its password on your Android device. "
    "Cutefish uses the same connection."};
inline constexpr Panel bluetooth{
    "bluetooth", "/tmp/luminux-bluetooth.request", "Open Bluetooth settings",
    "Pair a keyboard, mouse or headphones with your Android device to use them in Cutefish."};
inline constexpr Panel internet{
    "network", "/tmp/luminux-network.request", "Open Internet settings",
    "Manage the connection shared between Android and this desktop."};
inline constexpr Panel audio{
    "sound", "/tmp/luminux-sound.request", "Open sound settings",
    "Adjust the volume on your Android device."};
inline constexpr Panel screen{
    "display", "/tmp/luminux-display.request", "Open display settings",
    "Adjust your device display in Android. Use the Luminux toolbar to resize the desktop."};

// A close on the fixed, session-private file prompts the foreground Android
// UI for confirmation. It carries no data. Never truncate an existing file.
inline bool requestPanel(const Panel& panel)
{
    struct stat info {};
    if (::lstat(panel.request, &info) == 0) {
        if (!S_ISREG(info.st_mode) || info.st_size != 0 || info.st_nlink != 1)
            return false;
    } else if (errno != ENOENT) {
        return false;
    }
    const int fd = ::open(panel.request, O_CREAT | O_WRONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
    if (fd < 0)
        return false;
    const bool valid = ::fstat(fd, &info) == 0 && S_ISREG(info.st_mode)
            && info.st_size == 0 && info.st_nlink == 1;
    return ::close(fd) == 0 && valid;
}

inline void addPanel(Page& page, Panel panel)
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
        note->setText(requestPanel(panel)
                ? tr("Confirm in Luminux on your Android device. Return to Luminux to resume the desktop.")
                : tr("Could not reach Luminux. Open Settings on your Android device."));
    };
}

} // namespace settings::luminux
