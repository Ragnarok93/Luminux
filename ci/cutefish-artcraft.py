#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Adapt the pinned Cutefish importers and preserve ArtCraft launch confirmation."""
from pathlib import Path
import shutil
import subprocess

bar = Path("src/shell/menubar")


def change(name, old, new):
    path = bar / name
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"Unexpected Cutefish menu source in {path}")
    path.write_text(source.replace(old, new))


# Apply to cutefishos/cutefish-compositor 1140e1204f21f9ba75d1221a5c87db1da2d8cf66.
# A mismatched source must fail the build without fuzzy patching. Never
# substitute keyboard injection when an application has no menu protocol.
patch = Path(__file__).with_name("cutefish-menu.patch")
command = ["patch", "-p1", "--batch", "--forward", "--fuzz=0", "-i", str(patch)]
subprocess.run(command + ["--dry-run"], check=True)
subprocess.run(command, check=True)
shutil.copyfile(patch.with_name("cutefish-menu-policy.h"), bar / "cutefish-menu-policy.h")

# ShellSurface maps only after a client commits a nonempty buffer. A single
# nonblocking datagram to its supervisor prevents retries after a real window.
surface = "../../wm/shell_surface.cpp"
change(surface, '#include "wm/shell_surface.h"', '''#include "wm/shell_surface.h"
#include <cstdio>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>''')
change(surface, "    m_window = m_manager->createWindow(m_surface, init);",
       '''    if (!init.transientParent && m_processId > 0 &&
        (m_applicationId.starts_with("ai.storyteller.") || m_applicationId == "MaterialCraft")) {
        const int fd = ::socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        if (fd >= 0) {
            sockaddr_un addr{};
            addr.sun_family = AF_UNIX;
            std::snprintf(addr.sun_path, sizeof(addr.sun_path), "/tmp/w/ac-%lld",
                          static_cast<long long>(m_processId));
            // Termux PRoot translates AF_UNIX paths on bind/connect but not
            // on sendto. Connect first to reach the session's private /tmp.
            if (::connect(fd, reinterpret_cast<const sockaddr *>(&addr), sizeof(addr)) == 0)
                ::send(fd, "M", 1, MSG_NOSIGNAL);
            ::close(fd);
        }
    }
    m_window = m_manager->createWindow(m_surface, init);''')
