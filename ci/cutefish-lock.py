#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Use a host lock request for the passwordless nested Cutefish shell."""
from pathlib import Path


def replace(file, old, new):
    path = Path("src") / file
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"Unexpected lock integration point in {file}")
    path.write_text(source.replace(old, new))


# The nested shell has no usable PAM account or login manager. Reject
# requests *before* entering a transition. Never unlock an existing lock,
# touch the authentication code or tell D-Bus that the desktop is secure.
replace("session/session_controller.h", "    bool requestLock();", """\
    void setHostLock(bool enabled) { m_hostLock = enabled; }
    bool usesHostLock() const { return m_hostLock; }
    bool requestLock();""")
replace("session/session_controller.h", "    bool m_sleeping = false;",
        "    bool m_hostLock = false;\n    bool m_sleeping = false;")
replace("core/compositor_shell.cpp", "    m_screenSaver.registerService();", """\
    m_sessionController.setHostLock(m_options.noDrm && !m_options.login);
    m_screenSaver.registerService();""")
replace("session/session_controller.cpp", "bool SessionController::requestLock()\n{",
        "bool SessionController::requestLock()\n{\n    if (m_hostLock)\n        return false;")

# Keyboard shortcuts, unlike idle or D-Bus clients, ask Luminux for a
# confirmation. This file contains no credential, return value or command.
include = '#include "shell/controlcenter/luminux_request.h"'
screen = "session/screen_saver_service.cpp"
replace(screen, '#include "session/session_controller.h"',
        '#include "session/session_controller.h"\n' + include)
replace(screen, "    lock(nullptr);", """\
    if (m_session->usesHostLock()) {
        if (!m_session->isBlocked())
            luminux_android::requestMarker("/tmp/lock-desktop.request");
        return;
    }
    lock(nullptr);""")

menu = "shell/menubar/app_menus_model.cpp"
replace(menu, '#include "shell/shell.h"', '#include "shell/shell.h"\n' + include)
replace(menu, '    menu.addItem(tr("Log out"), [power] {', """\
    menu.addItem(tr("Lock desktop…"), [] {
        luminux_android::requestMarker("/tmp/lock-desktop.request");
    });
    menu.addItem(tr("Log out"), [power] {""")
