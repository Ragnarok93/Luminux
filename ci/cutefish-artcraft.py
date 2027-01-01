#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add a local menu only when the active window exports no native, GTK or DBusMenu."""
from pathlib import Path
import shutil

bar = Path("src/shell/menubar")


def change(name, old, new):
    path = bar / name
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"Unexpected Cutefish menu source in {path}")
    path.write_text(source.replace(old, new))


for part in ("actions", "policy", "menu"):
    shutil.copyfile(Path(__file__).with_name(f"cutefish-artcraft-{part}.h"), bar / f"cutefish-artcraft-{part}.h")

header = "application_menu.h"
source = "application_menu.cpp"
model = "app_menus_model.cpp"
change(header, "#include <chrono>", "#include <chrono>\n#include <functional>")
change(header, "class TaskWindows;", "class TaskWindows;\nstruct TaskWindow;")
change(header, "    ApplicationMenu(base::dbus::Connection *bus,",
       """    using Fallback = std::function<std::shared_ptr<compositor::MenuModel>(const TaskWindow &)>;
    ApplicationMenu(base::dbus::Connection *bus,""")
change(header, "AppMenuRegistrar *registrar);", "AppMenuRegistrar *registrar, Fallback fallback = {});")
change(header, "    AppMenuRegistrar *m_registrar;", "    AppMenuRegistrar *m_registrar;\n    Fallback m_fallback;")
change(source, "AppMenuRegistrar *registrar)\n", "AppMenuRegistrar *registrar, Fallback fallback)\n")
change(source, "    , m_registrar(registrar)", "    , m_registrar(registrar)\n    , m_fallback(std::move(fallback))")
change(source, "    if (!import) {\n        commit(title, nullptr);",
       """    if (!import) {
        const TaskWindow *client = m_windows.window(m_windows.activeWindow());
        auto local = client && m_fallback && importKey(address).empty() ? m_fallback(*client) : nullptr;
        commit(title, local.get(), local);""")
change(model, '#include "wm/window_manager.h"', '#include "wm/window_manager.h"\n#include "cutefish-artcraft-menu.h"')
change(model, "                                                          registrar);",
       "                                                          registrar, ArtCraftMenu::fallback(shell->windowManager()));")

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
