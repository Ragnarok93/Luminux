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
