// SPDX-License-Identifier: GPL-3.0-or-later
// Luminux Android controls in Cutefish. The guest never requests an
// arbitrary Android intent or needs access to the phone's system bus.
#pragma once

#include <cerrno>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace luminux_android {

// Only Cutefish page IDs. These can never dispatch a host Activity.
struct Panel {
    const char* page;
};

inline constexpr Panel wifi{"wlan"}, bluetooth{"bluetooth"}, internet{"network"},
    vpn{"vpn"}, hotspot{"hotspot"}, privacy{"privacy"}, audio{"sound"},
    screen{"display"}, power{"power"}, device{"about"}, security{"accounts"},
    clock{"datetime"}, keyboard{"keyboard"}, mouse{"mouse"},
    touchpad{"touchpad"}, touchscreen{"touchscreen"};

// A close on a fixed, session-private file signals the foreground Android
// service. It carries no data. Never truncate an existing file.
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

} // namespace luminux_android
