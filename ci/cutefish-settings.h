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
    const char* desktop = std::getenv("XDG_CURRENT_DESKTOP");
    if (std::string_view(panel.page) == "power" && desktop && std::string_view(desktop) == "Cutefish") {
        auto* dock = card->addChild<NavigationItem>(tr("Lapdock battery"));
        dock->setMinimumRowHeight(48);
        if (const auto* info = findPage("battery"))
            dock->setLeading<RowIcon>(info->icon, info->iconColor);
        dock->onClicked = [note] {
            note->setText(luminux_android::requestMarker("/tmp/luminux-lapdock.request")
                    ? tr("Choose a battery source in Luminux. Only devices that report their charge can appear in the menu bar.")
                    : tr("Could not reach Luminux. Open Lapdock battery in Session details."));
        };
    }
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

#ifdef LUMINUX_DISPLAY_PAGE
#include "base/timer.h"
#include "ui/application.h"
#include <charconv>

namespace settings::luminux {

// Read a bounded first line from the compositor's atomically published session files.
inline std::string statusLine(const char* path)
{
    const int fd = ::open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return {};
    struct stat st {};
    char bytes[48];
    const ssize_t count = ::fstat(fd, &st) == 0 && S_ISREG(st.st_mode)
            ? ::read(fd, bytes, sizeof(bytes)) : -1;
    ::close(fd);
    if (count < 1)
        return {};
    std::string result(bytes, count);
    return result.substr(0, result.find('\n'));
}

class Workspace : public Section
{
public:
    Workspace() : Section(cutefish::i18n::tr("Linux desktop"))
    {
        using cutefish::i18n::tr;
        setLayoutHints({.fillWidth = true});
        auto* card = addChild<Card>(Card::Style::List);
        size = card->addChild<InfoRow>(tr("Workspace size"));
        const auto mode = statusLine("/tmp/cutefish.status");
        if (mode == "zink" || mode == "software") {
            card->addChild<InfoRow>(tr("Shell renderer"),
                    mode == "zink" ? tr("Mesa Zink over Vulkan") : tr("Software"));
            rate = card->addChild<InfoRow>(tr("Shell refresh target"));
            poll.onTimeout = [this] { updateRate(); };
            poll.start(std::chrono::seconds(1));
            updateRate();
        }
        addChild<Footnote>(tr("This is the workspace seen by Linux apps. Use the Luminux toolbar to change the display size, scale or refresh rate."));
        auto* app = cutefish::ui::Application::instance();
        screens = app->screensChanged.connect([this] { updateSize(); });
        updateSize();
    }

private:
    void updateSize()
    {
        for (const auto& screen : cutefish::ui::Application::instance()->screens()) {
            const auto& rect = screen.geometry;
            size->setValue(std::to_string(int(rect.width)) + " × " + std::to_string(int(rect.height)));
            if (screen.primary)
                break;
        }
    }

    void updateRate()
    {
        const auto value = statusLine("/tmp/cutefish.stats");
        int hz = 0;
        const auto parsed = std::from_chars(value.data(), value.data() + value.size(), hz);
        const bool valid = parsed.ec == std::errc{} && parsed.ptr == value.data() + value.size()
                && hz > 0 && hz <= 500;
        rate->setValue(valid ? std::to_string(hz) + " Hz" : std::string());
    }

    InfoRow* size;
    InfoRow* rate = nullptr;
    cutefish::base::Subscription screens;
    cutefish::base::Timer poll;
};

} // namespace settings::luminux
#endif

#ifdef LUMINUX_SOUND_PAGE
#include "base/timer.h"
#include "widgets/sliderrow.h"
#include <pulse/pulseaudio.h>
#include <algorithm>
#include <cmath>

namespace settings::luminux {

// This session has one stereo sink. Its monitor carries playback to Android
// and must never appear as a microphone. Android chooses the physical device.
class PulsePage : public Page
{
public:
    explicit PulsePage(SettingsWindow& window)
        : Page(window, cutefish::i18n::tr("Sound"))
    {
        using cutefish::i18n::tr;
        addPanel(*this, luminux_android::audio);
        auto* section = content()->addChild<Section>(tr("Desktop audio"));
        section->setLayoutHints({.fillWidth = true});
        auto* card = section->addChild<Card>(Card::Style::List);
        mute = card->addChild<SwitchRow>(tr("Mute"));
        volume = card->addChild<SliderRow>(tr("Output volume"));
        volume->setRange(0, 100);
        volume->setStepSize(1);
        volume->setIcons("audio-volume-zero", "audio-volume-high");
        balance = card->addChild<SliderRow>(tr("Balance"));
        balance->setRange(-1, 1);
        balance->setStepSize(0.02);
        balance->setCaptions(tr("Left"), tr("Right"));
        note = section->addChild<Footnote>();
        card->setEnabled(false);
        if (::access("/tmp/audio-disabled", F_OK) == 0) {
            note->setText(tr("Desktop audio is off. Enable audio in Luminux when you start the next session."));
            return;
        }
        mute->onToggled = [this](bool checked) {
            send(pa_context_set_sink_mute_by_name(context, "luminux", checked, written, this));
        };
        volume->onMoved = [this](double percent) {
            pa_cvolume_scale(&levels, pa_volume_t(std::lround(std::clamp(percent, 0., 100.) * PA_VOLUME_NORM / 100.)));
            setVolume();
        };
        balance->onMoved = [this](double position) {
            pa_cvolume_set_balance(&levels, &channels, float(std::clamp(position, -1., 1.)));
            setVolume();
        };
        controls = card;
        note->setText(tr("Connecting to desktop audio…"));
        loop = pa_mainloop_new();
        if (loop)
            context = pa_context_new(pa_mainloop_get_api(loop), "Cutefish Settings");
        if (!context || pa_context_connect(context, "unix:/tmp/pulse/native", PA_CONTEXT_NOAUTOSPAWN, nullptr) < 0) {
            failed();
            return;
        }
        // Drive the nonblocking PulseAudio loop only while Settings owns
        // this page. Subscribe to changes instead of querying on every tick.
        poll.onTimeout = [this] {
            for (int i = 0; i < 12; ++i) {
                const int events = pa_mainloop_iterate(loop, 0, nullptr);
                if (events < 0 || !PA_CONTEXT_IS_GOOD(pa_context_get_state(context))) {
                    failed();
                    return;
                }
                if (!events)
                    break;
            }
            if (!subscribed && pa_context_get_state(context) == PA_CONTEXT_READY) {
                subscribed = true;
                pa_context_set_subscribe_callback(context, changed, this);
                send(pa_context_subscribe(context, PA_SUBSCRIPTION_MASK_SINK, written, this));
            }
        };
        poll.start(std::chrono::milliseconds(70));
    }

    ~PulsePage() override
    {
        poll.stop();
        if (context) {
            pa_context_disconnect(context);
            pa_context_unref(context);
        }
        if (loop)
            pa_mainloop_free(loop);
    }

private:
    void failed()
    {
        poll.stop();
        controls->setEnabled(false);
        note->setText(cutefish::i18n::tr("Desktop audio is unavailable. Check audio in Luminux session details."));
    }

    void send(pa_operation* operation)
    {
        if (!operation)
            failed();
        else
            pa_operation_unref(operation);
    }

    void setVolume()
    {
        send(pa_context_set_sink_volume_by_name(context, "luminux", &levels, written, this));
    }

    void refresh()
    {
        send(pa_context_get_sink_info_by_name(context, "luminux", received, this));
    }

    static void changed(pa_context*, pa_subscription_event_type_t, uint32_t, void* data)
    {
        static_cast<PulsePage*>(data)->refresh();
    }

    static void written(pa_context*, int ok, void* data)
    {
        auto* page = static_cast<PulsePage*>(data);
        if (ok)
            page->refresh();
        else
            page->failed();
    }

    static void received(pa_context*, const pa_sink_info* info, int end, void* data)
    {
        auto* page = static_cast<PulsePage*>(data);
        if (end < 0)
            page->failed();
        if (!info)
            return;
        page->levels = info->volume;
        page->channels = info->channel_map;
        page->mute->setChecked(info->mute);
        const auto peak = pa_cvolume_max(&info->volume);
        page->volume->setValue(std::min(100., 100. * peak / PA_VOLUME_NORM));
        page->balance->setValue(pa_cvolume_get_balance(&info->volume, &info->channel_map));
        page->balance->setSliderEnabled(peak != 0 && pa_channel_map_can_balance(&info->channel_map));
        page->controls->setEnabled(true);
        page->note->setText(cutefish::i18n::tr("Android routes playback to the selected speaker or headphones. Microphone input is unavailable."));
    }

    pa_mainloop* loop = nullptr;
    pa_context* context = nullptr;
    pa_cvolume levels {};
    pa_channel_map channels {};
    bool subscribed = false;
    Card* controls = nullptr;
    SwitchRow* mute;
    SliderRow* volume;
    SliderRow* balance;
    Footnote* note;
    cutefish::base::Timer poll;
};

} // namespace settings::luminux
#endif
