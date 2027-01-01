# SPDX-License-Identifier: GPL-3.0-or-later
"""Dedicated Firefox ESR windows for Cutefish web apps and the local T3 server."""
import os
from pathlib import Path
import stat
import subprocess


FIREFOX = "/usr/bin/firefox-esr"

# Leave security settings, updates, cookies and site storage to the browser.
# Avoid restoring a stale one-time pairing page or showing a setup tab per app.
FIRST_RUN = """user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.page", 0);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("startup.homepage_welcome_url", "");
user_pref("startup.homepage_welcome_url.additional", "");
user_pref("browser.sessionstore.resume_from_crash", false);
"""


def _profile(key):
    # Keep data separate from the package tree, removable desktop entries
    # and Firefox's normal profile registry. Only catalog keys reach here.
    base = Path.home() / ".local/share/luminux-webapps"
    profile = base / key
    for folder in (base, profile):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise PermissionError("Expected a user-owned profile directory.")
        if info.st_mode & 0o077:
            folder.chmod(0o700)
    try:
        with (profile / "user.js").open("x", encoding="ascii") as prefs:
            prefs.write(FIRST_RUN)
    except FileExistsError:
        if not stat.S_ISREG((profile / "user.js").lstat().st_mode):
            raise PermissionError("Expected a regular preferences file.")
    return profile


def _error(key, message):
    from PyQt6.QtWidgets import QApplication, QMessageBox
    qt = QApplication.instance() or QApplication(["luminux-webapp"])
    qt.setDesktopFileName("luminux-coding-" + key)
    QMessageBox.warning(None, "Firefox ESR", message)
    return 1


def launch(key, target):
    """Run exactly one catalog URL or a validated local handoff, without a shell."""
    if os.geteuid() == 0:
        return 64
    if key == "t3":
        from coding_t3 import browser_target
        if browser_target(target) is None:
            return 64
    else:
        from coding_tools import CHAT_URLS
        if key not in CHAT_URLS or target != CHAT_URLS[key]:
            return 64
    if not os.access(FIREFOX, os.X_OK):
        try:
            subprocess.Popen(["/tmp/luminux-store", "--firefox"], start_new_session=True)
            return 1
        except OSError:
            return _error(key, "Install Firefox ESR in App Store → AI, then reopen this app.")
    try:
        profile = _profile(key)
    except OSError:
        return _error(key, "Couldn’t open this app’s Firefox profile. Check permissions and free space in Home.")

    app_id = "luminux-coding-" + key
    env = os.environ.copy()
    for name in list(env):
        if name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "BROWSER", "MOZ_NO_REMOTE", "MOZ_APP_LAUNCHER",
                    "MOZ_PROFILE", "MOZ_LEGACY_PROFILES", "MOZ_ALLOW_DOWNGRADE", "MOZ_HEADLESS",
                    "GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE", "VK_DRIVER_FILES", "VK_ICD_FILENAMES",
                    "VK_ADD_DRIVER_FILES", "LUMINUX_REQUIRE_ZINK", "LIBGL_KOPPER_DRI2", "EGL_PLATFORM",
                    "MESA_VK_WSI_DEBUG", "NODEVICE_SELECT") or (
                name.startswith("MOZ_DISABLE_") and "SANDBOX" in name):
            env.pop(name)
    if env.get("WAYLAND_DISPLAY"):
        env["MOZ_ENABLE_WAYLAND"] = "1"
    # Scope remote activation to this app. --no-remote is obsolete in ESR 140
    # and would prevent reusing an already open profile.
    env["MOZ_APP_REMOTINGNAME"] = app_id
    command = [FIREFOX, "--name", app_id, "--class", app_id, "--profile", str(profile),
               "--new-window", target]
    try:
        if key == "t3":
            # The server controller owns this process. Replace the launcher
            # so closing the controller cannot orphan a Firefox instance.
            os.chdir(Path.home())
            os.execve(FIREFOX, command, env)
        result = subprocess.run(command, cwd=Path.home(), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode == 0:
            return 0
    except OSError:
        pass
    if key == "t3":
        return 1  # The local server controller offers a fresh pairing link.
    return _error(key, "Firefox ESR couldn’t open this window. Check for updates in the App Store and retry.")
