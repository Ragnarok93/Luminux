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

bool addDevicePanel(Page& page, std::string_view id);

inline void addPanel(Page& page, luminux_android::Panel panel, bool includeControls = true)
{
    using cutefish::i18n::tr;
    const bool live = includeControls && addDevicePanel(page, panel.page);
    auto* section = page.content()->addChild<Section>(live ? tr("More settings") : tr("Android"));
    section->setLayoutHints({.fillWidth = true});
    auto* card = section->addChild<Card>(Card::Style::List);
    auto* action = card->addChild<NavigationItem>(live ? tr("Open Android settings") : tr(panel.label));
    action->setName(std::string("android:") + panel.page);
    action->setMinimumRowHeight(48);
    if (const auto* info = findPage(panel.page))
        action->setLeading<RowIcon>(info->icon, info->iconColor);
    auto* note = section->addChild<Footnote>(live ? tr("Use Android for additional device options.") : tr(panel.description));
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

#ifdef LUMINUX_DEVICE_PANEL
#include "base/file_watcher.h"
#include "base/timer.h"
#include "ui/button.h"
#include <chrono>
#include <initializer_list>
#include <map>

namespace settings::luminux {

namespace {
using cutefish::i18n::tr;
using Readings = std::map<std::string, std::string>;

// This directory is shared with Linux apps. Never use the contents for a
// command, file name or permission decision. Android enforces all access.
Readings deviceReadings()
{
    const int fd = ::open("/tmp/luminux-device", O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return {};
    struct stat st {};
    char data[4097];
    const ssize_t length = ::fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_nlink == 1
            && st.st_size > 0 && st.st_size <= 4096 ? ::read(fd, data, sizeof(data)) : -1;
    ::close(fd);
    if (length <= 0 || length != st.st_size)
        return {};

    Readings values;
    std::string_view lines(data, size_t(length));
    while (!lines.empty()) {
        const auto end = lines.find('\n');
        const auto line = lines.substr(0, end);
        const auto split = line.find('=');
        if (split == 0 || split == line.npos || split > 32 || line.size() > 192)
            return {};
        for (unsigned char ch : line)
            if (ch < 32 || ch > 126)
                return {};
        if (!values.emplace(line.substr(0, split), line.substr(split + 1)).second)
            return {};
        if (end == lines.npos)
            break;
        lines.remove_prefix(end + 1);
    }
    if (values["mode"] != "chroot" && values["mode"] != "proot")
        return {};
    return values;
}

class DevicePanel : public Section
{
    struct Choice {
        std::string title;
        const char* action;
    };

public:
    DevicePanel(std::string_view id, const Readings& initial)
        : Section(tr("Android device")), m_mode(initial.at("mode"))
    {
        setLayoutHints({.fillWidth = true});
        m_card = addChild<Card>(Card::Style::List);
        const bool root = m_mode == "chroot";
        if (id == "wlan") {
            if (root)
                toggle("wifi", tr("Wi-Fi"), "wifi-on", "wifi-off");
            else
                info("wifi", tr("Wi-Fi"));
            link(tr("Wi-Fi networks"), "wifi-networks");
            info("speed", tr("Wi-Fi link speed"));
            info("network", tr("Active connection"));
            info("internet", tr("Internet access"));
            info("metered", tr("Metered connection"));
        } else if (id == "bluetooth") {
            if (root)
                toggle("bluetooth", tr("Bluetooth"), "bluetooth-on", "bluetooth-off");
            else
                info("bluetooth", tr("Bluetooth"));
            link(tr("Nearby devices"), "bluetooth-devices");
            info("input", tr("Input devices"));
            info("output", tr("Android media route"));
        } else if (id == "network") {
            info("network", tr("Active connection"));
            info("internet", tr("Internet access"));
            info("vpn", tr("VPN for Luminux"));
            info("metered", tr("Metered connection"));
            info("datasaver", tr("Data Saver"));
            info("dns", tr("Private DNS"));
            info("proxy", tr("Network proxy"));
        } else if (id == "vpn") {
            info("vpn", tr("VPN for Luminux"));
            link(tr("Manage IKEv2 VPN in Luminux"), "vpn-profiles");
            m_help = tr("Android decides which apps use a VPN. Use your provider’s app for other VPN services.");
        } else if (id == "hotspot") {
            info("hotspot", tr("Hotspot"));
            info("network", tr("Active connection"));
            m_help = tr("Use Android to manage tethering and the hotspot password.");
        } else if (id == "display") {
            info("display", tr("Display"));
            buttons("brightness", tr("Luminux brightness"),
                    {{tr("−"), "dimmer"}, {tr("+"), "brighter"}, {tr("Reset"), "brightness-reset"}});
            toggle("awake", tr("Keep screen awake"), "awake-on", "awake-off");
            toggle("adaptive", tr("Adaptive brightness"), "adaptive-on", "adaptive-off");
            toggle("rotation", tr("Auto-rotate"), "rotation-on", "rotation-off");
            buttons("timeout", tr("Screen timeout"), {{tr("30 sec"), "timeout-30"},
                    {tr("2 min"), "timeout-120"}, {tr("10 min"), "timeout-600"}});
            link(tr("Desktop refresh rate and controls"), "display-rates");
            m_system = true;
        } else if (id == "sound") {
            info("output", tr("Android media route"));
            buttons("volume", tr("Media volume"), {{tr("−"), "volume-down"}, {tr("+"), "volume-up"}});
            buttons("", tr("Media sound"), {{tr("Mute"), "mute"}, {tr("Unmute"), "unmute"}});
            toggle("haptics", tr("Touch feedback"), "haptics-on", "haptics-off");
            toggle("touchsound", tr("Touch sounds"), "touchsound-on", "touchsound-off");
            link(tr("Desktop audio output"), "audio-output");
            m_system = true;
        } else if (id == "power") {
            info("battery", tr("Phone battery"));
            info("thermal", tr("Thermal status"));
            if (root)
                toggle("saver", tr("Battery Saver"), "saver-on", "saver-off");
            else
                info("saver", tr("Battery Saver"));
            toggle("awake", tr("Keep screen awake"), "awake-on", "awake-off");
            info("timeout", tr("Screen timeout"));
        } else if (id == "datetime") {
            buttons("clock", tr("Phone clock"), {{tr("12-hour"), "clock-12"}, {tr("24-hour"), "clock-24"}});
            m_system = true;
        } else if (id == "about") {
            info("platform", tr("Android version"));
            info("patch", tr("Security update"));
        } else if (id == "accounts") {
            info("lock", tr("Device screen lock"));
            m_help = tr("Use Android to manage the phone’s screen lock and biometrics.");
        } else if (id == "privacy") {
            info("camera", tr("Camera access"));
            info("microphone", tr("Microphone access"));
            m_help = tr("This Linux desktop has no direct camera or microphone input.");
        } else if (id == "keyboard" || id == "touchpad" || id == "mouse") {
            info("input", tr("Input devices"));
            if (id == "keyboard")
                link(tr("Choose an Android keyboard"), "input-method");
            else
                link(tr("Mouse and touchpad controls"), "pointer-controls");
            info("bluetooth", tr("Bluetooth"));
            link(tr("Nearby devices"), "bluetooth-devices");
        } else if (id == "touchscreen") {
            toggle("rotation", tr("Auto-rotate"), "rotation-on", "rotation-off");
            toggle("haptics", tr("Touch feedback"), "haptics-on", "haptics-off");
            toggle("touchsound", tr("Touch sounds"), "touchsound-on", "touchsound-off");
            m_system = true;
        }

        m_note = addChild<Footnote>();
        m_clear.setSingleShot(true);
        m_clear.onTimeout = [this] {
            m_waiting = false;
            updateNote();
        };
        // The Android writer replaces the file atomically. Watch the
        // directory while the page exists, and coalesce bursts on the UI loop.
        m_refresh.onTimeout = [this] { apply(deviceReadings()); };
        m_watch = cutefish::base::FileWatch::directory("/tmp", [this](const std::string& file) {
            if ((file.empty() || file == "luminux-device") && !m_refresh.isActive())
                m_refresh.start(std::chrono::milliseconds(80));
        });
        m_refresh.setSingleShot(m_watch.isActive());
        if (!m_watch.isActive())
            m_refresh.start(std::chrono::seconds(2));
        apply(initial);
    }

private:
    void info(const char* key, const std::string& title)
    {
        auto* row = m_card->addChild<InfoRow>(title);
        m_values.emplace(key, [row](const std::string& value) { row->setValue(value); });
    }

    void link(const std::string& title, const char* action)
    {
        auto* row = m_card->addChild<NavigationItem>(title);
        row->setMinimumRowHeight(48);
        row->setName(std::string("luminux:") + action);
        row->onClicked = [this, action] { request(action); };
    }

    void toggle(const char* key, const std::string& title, const char* on, const char* off)
    {
        buttons(key, title, {{tr("On"), on}, {tr("Off"), off}});
    }

    void buttons(const char* key, const std::string& title, std::initializer_list<Choice> choices)
    {
        auto* row = m_card->addChild<ListRow>(title);
        row->setMinimumRowHeight(48);
        row->setInteractive(false);
        if (*key) {
            auto* label = row->addContent<SecondaryLabel>();
            label->setLayoutHints({.maximumWidth = 140});
            label->setElide(cutefish::ui::Label::Elide::Right);
            m_values.emplace(key, [label](const std::string& value) { label->setText(value); });
        }
        for (const auto& choice : choices) {
            auto* button = row->addContent<cutefish::ui::Button>(choice.title);
            button->setName(std::string("luminux:") + choice.action);
            button->onClicked = [this, action = choice.action] { request(action); };
        }
    }

    void request(const char* action)
    {
        // Only compile-time choices reach the marker. Do not change the
        // displayed values until Android reports back, including on refusal.
        const std::string path = std::string("/tmp/luminux-control-") + action + ".request";
        m_waiting = luminux_android::requestMarker(path.c_str());
        m_note->setText(m_waiting ? tr("Waiting for Luminux…") : tr("Could not reach Luminux. Try again."));
        m_note->setVisible(true);
        m_clear.start(std::chrono::seconds(18));
    }

    void updateNote()
    {
        std::string message = m_help;
        if (!m_connected)
            message = tr("Waiting for device settings from Luminux…");
        else if (m_system && m_state["write"] == "Ask")
            message = tr("Android may ask you to allow Luminux to change system settings.");
        m_note->setText(message);
        m_note->setVisible(!message.empty());
    }

    void apply(Readings next)
    {
        const bool online = next["mode"] == m_mode;
        if (online != m_connected) {
            m_connected = online;
            m_card->setEnabled(online);
            if (!online)
                m_waiting = false;
        }
        if (online) {
            for (const auto& [key, set] : m_values)
                if (m_state[key] != next[key])
                    set(next[key]);
        }
        const bool response = m_waiting && online && !next["result"].empty()
                              && !next["seq"].empty() && m_state["seq"] != next["seq"];
        const bool refresh = m_state["write"] != next["write"] || m_state["mode"] != next["mode"];
        m_state = std::move(next);
        if (response) {
            m_waiting = false;
            m_note->setText(m_state["result"]);
            m_note->setVisible(true);
            m_clear.start(std::chrono::seconds(6));
        } else if (refresh && (!online || !m_waiting)) {
            updateNote();
        }
    }

    std::string m_mode;
    std::string m_help;
    bool m_system = false;
    bool m_waiting = false;
    bool m_connected = false;
    Readings m_state;
    std::map<std::string, std::function<void(const std::string&)>> m_values;
    Card* m_card;
    Footnote* m_note;
    cutefish::base::Timer m_clear;
    cutefish::base::Timer m_refresh;
    cutefish::base::FileWatch m_watch;
};

} // namespace

bool addDevicePanel(Page& page, std::string_view id)
{
    if (id != "wlan" && id != "bluetooth" && id != "network" && id != "vpn" && id != "hotspot"
        && id != "display" && id != "power" && id != "sound" && id != "datetime" && id != "keyboard"
        && id != "mouse" && id != "touchpad" && id != "touchscreen"
        && id != "about" && id != "accounts" && id != "privacy")
        return false;
    const auto readings = deviceReadings();
    if (readings.empty())
        return false;
    page.content()->addChild<DevicePanel>(id, readings);
    return true;
}

} // namespace settings::luminux
#endif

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
