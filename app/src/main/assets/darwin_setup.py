# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish frontend for download approval and guest-only installation."""
import os
from pathlib import Path
import re
import stat
import time

from PyQt6.QtCore import Qt, QProcess, QProcessEnvironment, QTimer
from PyQt6.QtWidgets import QDialog, QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout

TMP = Path("/tmp")
CANCEL = "luminux-darling.cancel"
ARCHIVES = ("host-arm64.tar.xz", "macho.tar.xz")
FAILURES = {
    "cancelled": "Download cancelled.",
    "offline": "Couldn’t reach the download server. Check your connection and try again.",
    "busy": "Another installation is in progress. Try again when it finishes.",
    "space": "Free space on the phone and try again.",
    "expired": "This Darling download has expired. Check for a Luminux update.",
    "failed": "Luminux couldn’t download and verify Darling. Try again.",
}


def marker(name):
    # Match the Store's empty request protocol. Never truncate an existing file.
    fd = os.open(TMP / name, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        entry = os.fstat(fd)
        if not stat.S_ISREG(entry.st_mode) or entry.st_size or entry.st_nlink != 1:
            raise OSError("Invalid marker")
    finally:
        os.close(fd)


def status():
    try:
        fd = os.open(TMP / "luminux-store.status", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                data = stream.read(161)
                match = re.fullmatch(rb"([0-9]{1,20}) ([a-z0-9.+-]{1,100}) ([a-z0-9]{1,24}) (?:on|off)\n", data)
                if match:
                    return int(match[1]), match[2].decode(), match[3].decode()
    except OSError:
        pass
    return 0, "", ""


def archives(remove=None):
    # Only remove the same two files we started with. Pin the directory
    # so a replacement symlink cannot redirect either unlink into Home.
    folder = TMP / "luminux-darling"
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            files = [os.stat(name, dir_fd=fd, follow_symlinks=False) for name in ARCHIVES]
            if not all(stat.S_ISREG(f.st_mode) and f.st_size and f.st_nlink == 1 for f in files):
                return None
            identity = [(f.st_dev, f.st_ino, f.st_size, f.st_mtime_ns) for f in files]
            if remove == identity:
                for name in ARCHIVES:
                    os.unlink(name, dir_fd=fd)
                folder.rmdir()
            return identity
        finally:
            os.close(fd)
    except OSError:
        return None


class SetupDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Install Darling")
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Darling setup progress")
        self.bar.setRange(0, 0)
        layout.addWidget(self.bar)
        self.button = QPushButton("Cancel")
        self.button.clicked.connect(self.reject)
        layout.addWidget(self.button, alignment=Qt.AlignmentFlag.AlignRight)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.install = QProcess(self)
        self.stalled = QTimer(self)
        self.stalled.setSingleShot(True)
        self.stalled.setInterval(30 * 60 * 1000)
        self.stalled.timeout.connect(self.timeout)
        self.install.readyReadStandardOutput.connect(self.output)
        self.install.readyReadStandardError.connect(self.error_output)
        self.install.finished.connect(self.installed)
        self.install.errorOccurred.connect(self.process_error)
        self.error = ""
        self.pending = b""
        self.waiting = self.installing = self.success = False

    def begin(self):
        if os.environ.get("LUMINUX_CATALOG_INSTALL") != "1":
            return self.finish("Use the Debian 13 catalog installation to set up Darling.")
        if os.geteuid() == 0 or os.getuid() == 0:
            return self.finish("Run setup from the ordinary Linux desktop account.")
        self.serial = status()[0]
        self.files = archives()
        if self.files:
            return self.extract()
        try:
            cancel = TMP / CANCEL
            if os.path.lexists(cancel):
                old = cancel.lstat()
                if not stat.S_ISREG(old.st_mode) or old.st_size or old.st_nlink != 1:
                    raise OSError("Invalid cancellation marker")
                cancel.unlink()
            marker("luminux-store-darling.request")
        except OSError:
            return self.finish("Couldn’t contact Luminux. Restart the desktop and try again.")
        self.waiting = True
        self.message.setText("Waiting for the package service…")
        self.deadline = time.monotonic() + 20
        self.timer.start(300)

    def finish(self, text, success=False):
        self.stalled.stop()
        self.timer.stop()
        self.waiting = self.installing = False
        self.success = success
        self.message.setText(text)
        self.bar.hide()
        self.button.setText("Close")
        self.button.setEnabled(True)

    def cancel_download(self):
        try:
            marker(CANCEL)
        except OSError:
            self.finish("Couldn’t cancel the download. Wait for it to finish or retry.")
            return False
        return True

    def reject(self):
        if self.installing or (self.waiting and not self.cancel_download()):
            return
        self.timer.stop()
        self.done(int(self.success))

    def poll(self):
        seq, action, phase = status()
        if seq > self.serial and action == "darling":
            self.serial = seq
            if phase in FAILURES:
                return self.finish(FAILURES[phase])
            if phase == "done":
                self.files = archives()
                if not self.files:
                    return self.finish("The download is incomplete. Reopen setup to try again.")
                return self.extract()
            if phase == "confirm":
                self.message.setText("Preparing the Darling download…")
                self.deadline = time.monotonic() + 180
            elif phase == "refresh":
                self.message.setText("Checking the Darling download…")
                self.deadline = time.monotonic() + 300
            elif re.fullmatch(r"download(?:[0-9]|[1-9][0-9]|100)", phase):
                self.message.setText("Downloading Darling…" if phase != "download100" else "Verifying download…")
                self.bar.setRange(0, 100)
                self.bar.setValue(int(phase[8:]))
                self.deadline = time.monotonic() + 300
        if time.monotonic() >= self.deadline and self.cancel_download():
            self.finish("No response from the package service. Reopen setup to retry.")

    def extract(self):
        self.waiting = False
        self.installing = True
        self.button.setEnabled(False)
        self.timer.stop()
        self.message.setText("Checking the downloaded files…")
        self.bar.setRange(0, 0)
        env = QProcessEnvironment.systemEnvironment()
        for key in ("LD_PRELOAD", "LD_LIBRARY_PATH"):
            env.remove(key)
        self.install.setProcessEnvironment(env)
        self.install.setStandardInputFile(QProcess.nullDevice())
        self.stalled.start()
        self.install.start("/usr/bin/python3", ["-Esu", str(TMP / "darwin_install.py")])

    def output(self):
        data = self.pending + bytes(self.install.readAllStandardOutput())
        *lines, partial = data.split(b"\n")
        self.pending = partial[:100]
        for line in lines:
            text = line.decode("utf-8", "replace")
            match = re.fullmatch(r"Installing Darling… ([0-9]{1,2})%", text)
            if match:
                self.message.setText("Installing Darling…")
                self.bar.setRange(0, 100)
                self.bar.setValue(int(match[1]))
            elif text in ("Verifying Darling downloads…", "Checking Darling framework links…"):
                self.message.setText(text)
                self.bar.setRange(0, 0)
            else:
                continue
            self.stalled.start()

    def error_output(self):
        self.error = (self.error + bytes(self.install.readAllStandardError()).decode("utf-8", "replace"))[:200]

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.finish("Couldn’t start the Darling installer. Restart the desktop and try again.")

    def installed(self, code, result):
        self.stalled.stop()
        self.error_output()
        if result == QProcess.ExitStatus.NormalExit and code == 0:
            archives(remove=self.files)
            return self.finish("Darling installed. Press Test Darling before using Open.", success=True)
        error = self.error.strip()
        # The installer emits one human-readable line. Suppress tracebacks,
        # paths and control characters from Python or the dynamic loader.
        if not re.fullmatch(r"[A-Za-z][a-zA-Z0-9, .]{1,150}\.", error):
            error = "Couldn’t install Darling. Check free space in Home and try again."
        if "download" in error.lower() or "archives" in error.lower():
            error += " Restart the desktop to get a new download."
        self.finish(error)

    def timeout(self):
        self.message.setText("Setup stopped responding. Cleaning up temporary files…")
        self.install.terminate()


def setup(parent):
    if QMessageBox.question(parent, "Set up experimental Darling?",
            "Download 355 MB or reuse verified downloads. Allow 6 GiB free. Darling and app data stay in Home. Only open apps you trust.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
        return False
    dialog = SetupDialog(parent)
    dialog.begin()
    try:
        return bool(dialog.exec())
    finally:
        dialog.deleteLater()
