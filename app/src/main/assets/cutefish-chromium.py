#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch the Debian ARM64 browser in the current Cutefish session."""
import os
from pathlib import Path
import resource
import stat
import subprocess
import sys
import tempfile
import time

BROWSER = Path("/usr/lib/chromium/chromium")
# The nested shell has no X11 display or accelerated DMA-BUF client path.
WAYLAND = ["--ozone-platform=wayland", "--disable-gpu", "--disable-dev-shm-usage",
           "--no-first-run", "--no-default-browser-check"]
SANDBOX = (b"no usable sandbox", b"suid sandbox", b"setuid sandbox",
           b"failed to move to new namespace", b"namespace sandbox", b"credentials::movetonewusernamespace")


def arm64():
    try:
        with BROWSER.open("rb") as binary:
            header = binary.read(20)
        return (header[:6] == b"\x7fELF\x02\x01" and header[18:20] == b"\xb7\0"
                and os.access(BROWSER, os.X_OK))
    except OSError:
        return False


def standard_args(args):
    # Desktop entries may request a new window or pass links. Never allow
    # flags from a .desktop file to alter process isolation or profile paths.
    return [arg for arg in args if arg in ("--incognito", "--new-window", "about:blank")
            or arg.startswith(("https://", "http://", "file:///"))]


def run(args, env):
    start = time.monotonic()
    try:
        with subprocess.Popen([str(BROWSER), *WAYLAND, *args], env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as process:
            # Bound memory and never write URLs or profile paths to session logs.
            tail = b""
            while chunk := process.stderr.read1(8192):
                tail = (tail + chunk)[-16384:]
            status = process.wait()
    except OSError:
        return "The Chromium executable could not start. Check the Debian installation.", False
    if not status or time.monotonic() - start > 45:
        return "", False
    log = tail.lower()
    if any(key in log for key in SANDBOX):
        return "This Linux session could not start Chromium’s browser sandbox.", True
    if b"singleton" in log or b"profile appears to be in use" in log:
        return "The Chromium profile is in use. Close other Chromium windows and try again.", False
    if b"error while loading shared libraries" in log:
        return "Debian is missing a Chromium library. Repair the package in Linux and try again.", False
    if b"wayland" in log and b"platform failed to initialize" in log:
        return "Chromium could not connect to the Wayland desktop.", False
    return f"Chromium stopped during startup (exit {status}).", False


def request_browser():
    # Android requires its own confirmation. No guest URI or command crosses.
    fd = os.open("/tmp/luminux-browser.request",
                 os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size or info.st_nlink != 1:
            raise OSError("Invalid request")
    finally:
        os.close(fd)


def prompt(reason, can_retry):
    from PyQt6.QtCore import QTimer, Qt
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
    qt = QApplication.instance() or QApplication(["luminux-chromium"])
    qt.setDesktopFileName("chromium")
    qt.setWindowIcon(QIcon.fromTheme("chromium"))
    dialog = QDialog()
    dialog.setWindowTitle("Chromium")
    dialog.setFixedWidth(504)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(24, 20, 24, 22)
    box.setSpacing(14)

    def paragraph(value, style=""):
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setStyleSheet(style or "font-size: 14px")
        box.addWidget(label)

    paragraph("Chromium couldn’t open", "font-size: 21px; font-weight: 600")
    paragraph(reason + " You can open Android’s browser separately. No address will be sent.")
    buttons = QHBoxLayout()
    if can_retry:
        paragraph("Opening once without the sandbox puts your Linux files and Luminux data at risk from malicious pages. "
                  "Use only trusted content. A temporary profile won’t protect your files.",
                  "color: #912f12; background: #ffede3; padding: 13px; border-radius: 12px; font-size: 14px")
    box.addLayout(buttons)

    def action(title, result, color):
        button = QPushButton(title)
        button.setAutoDefault(False)
        button.setStyleSheet(f"QPushButton {{ color: {color}; background: #edf1fb; border-radius: 16px;"
                             "font-weight: 600; padding: 9px 14px; } QPushButton:disabled { color: #777; }"
                             "QPushButton:focus { border: 1px solid #297bef; }")
        button.clicked.connect(lambda: dialog.done(result))
        buttons.addWidget(button)
        return button

    cancel = action("Close", 0, "#334259")
    cancel.setDefault(True)
    cancel.setFocus()
    buttons.addStretch()
    if can_retry:
        once = action("Open once without sandbox", 2, "#993011")
        once.setEnabled(False)
        QTimer.singleShot(1200, lambda: once.setEnabled(True))
    action("Android browser", 1, "#105ac5")
    return dialog.exec()


def temporary(env):
    # Fresh profile for each explicit decision. Do not replay links or use
    # normal cookies, saved sessions, extensions or sign-in state.
    with tempfile.TemporaryDirectory(prefix="luminux-once-", dir="/tmp") as folder:
        private = dict(env, HOME=folder, XDG_CONFIG_HOME=folder + "/config",
                       XDG_CACHE_HOME=folder + "/cache", XDG_DATA_HOME=folder + "/data",
                       TMPDIR=folder)
        page = Path(folder) / "start.html"
        page.write_text("""<!doctype html><meta charset="utf-8"><title>Temporary session</title>
<style>body{font:17px/1.55 sans-serif;background:#edf3ff;color:#26384f;margin:12vh 10vw}
main{background:white;border-radius:24px;padding:36px;max-width:620px;margin:auto}
h1{font-size:28px;margin:.4em 0}b{color:#9b351a}small{color:#135cc3;font-weight:bold}</style>
<main><small>LUMINUX · CHROMIUM ARM64</small><h1>Temporary session</h1>
<b>The browser sandbox is off.</b> Only open trusted content. Avoid signing in or entering private information.
<p>Close this window to end the session. Next time, Chromium will try its sandbox again.</p></main>""",
                        encoding="utf-8")
        return run(["--no-sandbox", "--user-data-dir=" + folder + "/profile",
                    "--disable-sync", "--disable-extensions", "--disable-background-networking",
                    "--disable-component-update", "--disable-background-mode",
                    "--disable-breakpad", "--disable-crash-reporter", page.as_uri()], private)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    env = os.environ.copy()
    for key in ("LD_LIBRARY_PATH", "GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE", "VK_DRIVER_FILES",
                "VK_ICD_FILENAMES", "LUMINUX_REQUIRE_ZINK", "NODEVICE_SELECT", "LIBGL_KOPPER_DRI2"):
        env.pop(key, None)
    if os.geteuid() == 0 or not arm64():
        reason, can_retry = "A non-root desktop and the Debian ARM64 Chromium package are required.", False
    else:
        reason, can_retry = run(standard_args(sys.argv[1:]), env)
    while reason:
        print("Luminux Chromium:", reason, file=sys.stderr, flush=True)
        choice = prompt(reason, can_retry)
        if choice == 1:
            try:
                request_browser()
                return 0
            except OSError:
                return 1
        if choice != 2 or not can_retry:
            return 1
        try:
            reason, _ = temporary(env)
        except OSError:
            reason = "Chromium couldn’t create or clean up its temporary profile. End this session and check storage."
        can_retry = False
    return 0


if __name__ == "__main__":
    sys.exit(main())
