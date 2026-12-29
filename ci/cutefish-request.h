// SPDX-License-Identifier: GPL-3.0-or-later
// Luminux Android controls in Cutefish. The guest never requests an
// arbitrary Android intent or needs access to the phone's system bus.
#pragma once

#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace luminux_android {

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
inline constexpr Panel vpn{
    "vpn", "/tmp/luminux-vpn.request", "Open VPN settings",
    "Manage VPN connections on Android. Android controls which apps use the VPN."};
inline constexpr Panel hotspot{
    "hotspot", "/tmp/luminux-hotspot.request", "Open Android network settings",
    "Choose Mobile Hotspot or Tethering on your Android device to share a connection."};
inline constexpr Panel privacy{
    "privacy", "/tmp/luminux-privacy.request", "Open privacy settings",
    "Manage camera and microphone access on Android. This desktop has no direct camera or microphone input."};
inline constexpr Panel audio{
    "sound", "/tmp/luminux-sound.request", "Open sound settings",
    "Adjust the volume on your Android device."};
inline constexpr Panel screen{
    "display", "/tmp/luminux-display.request", "Open display settings",
    "Adjust your device display in Android. Use the Luminux toolbar to resize the desktop."};
inline constexpr Panel power{
    "power", "/tmp/luminux-power.request", "Open battery saver settings",
    "Android manages power and sleep. Change the screen timeout in Android display settings."};
inline constexpr Panel device{
    "about", "/tmp/luminux-device.request", "Open device information",
    "Android manages the device name. The Linux host name shown below can differ from it."};
inline constexpr Panel security{
    "accounts", "/tmp/luminux-security.request", "Open device security settings",
    "This desktop uses a single Linux user. Set up your device PIN, password or biometrics in Android."};
inline constexpr Panel clock{
    "datetime", "/tmp/luminux-clock.request", "Open date and time settings",
    "Android sets the system clock. Choose the Cutefish clock format above."};
inline constexpr Panel keyboard{
    "keyboard", "/tmp/luminux-keyboard.request", "Open physical keyboard settings",
    "Manage connected keyboards on Android. Adjust the desktop layout and key repeat in Cutefish."};
inline constexpr Panel ime{
    "keyboard", "/tmp/luminux-ime.request", "Open on-screen keyboard settings",
    "Choose an Android input method. Luminux hides the on-screen keyboard when a physical keyboard is connected."};
inline constexpr Panel mouse{
    "mouse", "/tmp/luminux-pointer.request", "Open Android settings",
    "Search Android settings for pointer speed or mouse. Use Luminux to change mouse capture."};
inline constexpr Panel touchpad{
    "touchpad", "/tmp/luminux-pointer.request", "Open Android settings",
    "Search Android settings for touchpad or pointer speed. Available gestures depend on the device."};
inline constexpr Panel touchscreen{
    "touchscreen", "/tmp/luminux-display.request", "Open display settings",
    "Android handles touch input and screen orientation."};

// A close on a fixed, session-private file signals the foreground Android
// UI. It carries no data. Never truncate an existing file.
inline bool requestMarker(const char *path)
{
    struct stat info {};
    if (::lstat(path, &info) == 0) {
        if (!S_ISREG(info.st_mode) || info.st_size != 0 || info.st_nlink != 1)
            return false;
    } else if (errno != ENOENT) {
        return false;
    }
    const int fd = ::open(path, O_CREAT | O_WRONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
    if (fd < 0)
        return false;
    const bool valid = ::fstat(fd, &info) == 0 && S_ISREG(info.st_mode)
            && info.st_size == 0 && info.st_nlink == 1;
    return ::close(fd) == 0 && valid;
}

inline bool requestPanel(const Panel& panel)
{
    return requestMarker(panel.request);
}

} // namespace luminux_android
