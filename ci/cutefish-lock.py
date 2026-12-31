#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep passwordless Cutefish from offering a lock it cannot authenticate."""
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
    bool requestLock();""")
replace("session/session_controller.h", "    bool m_sleeping = false;",
        "    bool m_hostLock = false;\n    bool m_sleeping = false;")
replace("core/compositor_shell.cpp", "    m_screenSaver.registerService();", """\
    m_sessionController.setHostLock(m_options.noDrm && !m_options.login);
    m_screenSaver.registerService();""")
replace("session/session_controller.cpp", "bool SessionController::requestLock()\n{",
        "bool SessionController::requestLock()\n{\n    if (m_hostLock)\n        return false;")
