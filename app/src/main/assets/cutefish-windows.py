#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged Hangover launcher for Cutefish on Debian ARM64."""
import fcntl
import os
from pathlib import Path
import runpy
import stat
import struct
import subprocess
import sys
import tempfile

WINE = "/usr/bin/wine"
WINEBOOT = "/usr/bin/wineboot"
PREFIX = Path.home() / ".local/share/luminux-windows/prefix"
REEF = "/tmp/luminux-reef"
STATUS = Path("/tmp/windows.status")
MACHINES = {0x014C: ("x86", 0x10B), 0x8664: ("x64", 0x20B), 0xAA64: ("arm64", 0x20B)}
LABELS = {"x86": "x86 · FEX", "x64": "x64 · FEX", "arm64": "ARM64"}


class WindowsError(Exception):
    pass


def report(state, route="none", arch="none"):
    # Never copy filenames, command lines or program output into diagnostics.
    try:
        with tempfile.NamedTemporaryFile(dir=STATUS.parent, delete=False) as f:
            f.write(f"{state} {route} {arch}\n".encode("ascii"))
        os.replace(f.name, STATUS)
    except OSError:
        pass


def pe_arch(path):
    """Identify supported PE images without reading or loading executable code."""
    if not path.is_absolute() or path.suffix.lower() != ".exe" or not path.is_file():
        raise WindowsError("Choose a local Windows .exe file.")
    invalid = "This file is not a complete Windows executable."
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NONBLOCK | os.O_NOFOLLOW)) as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise WindowsError(invalid)
        header = f.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise WindowsError(invalid)
        offset, = struct.unpack_from("<I", header, 60)
        if offset < 64 or offset + 26 > info.st_size:
            raise WindowsError(invalid)
        f.seek(offset)
        data = f.read(26)
        if len(data) != 26 or data[:4] != b"PE\x00\x00":
            raise WindowsError(invalid)
        machine, sections, size, flags, magic = struct.unpack_from("<HH12xHHH", data, 4)
        if machine not in MACHINES:
            raise WindowsError("Choose a Windows app for ARM64, x86 or x64.")
        arch, expected_magic = MACHINES[machine]
        if not flags & 2 or flags & 0x2000:
            raise WindowsError("Choose the main .exe file instead of a library.")
        if (magic != expected_magic or size < (96 if magic == 0x10B else 112)
                or not 1 <= sections <= 96 or offset + 24 + size + 40 * sections > info.st_size):
            raise WindowsError(invalid)
        f.seek(offset + 24 + 68)
        if f.read(2) not in (b"\x02\x00", b"\x03\x00"):
            raise WindowsError("Only Windows desktop and console programs are supported.")
        return arch


def graphics(force_cpu=False):
    # The APK stages this helper even if the user opted out of installing
    # Reef. Its graphics policy requires successful session GPU probes.
    route, env = runpy.run_path(REEF)["graphics"](force_cpu)
    for name in ("WINEARCH", "WINESERVER", "WINELOADER", "WINEDLLPATH", "WINEPATH"):
        env.pop(name, None)
    env.update(WINEPREFIX=str(PREFIX), WINEDLLOVERRIDES="mscoree,mshtml=", WINEDEBUG="-all",
               HODLL="libwow64fex.dll", HODLL64="libarm64ecfex.dll")
    return route, env


def initialize(env):
    """Configure our prefix once and retry incomplete first starts."""
    if os.geteuid() == 0:
        raise WindowsError("Open Windows applications from your regular desktop account.")
    PREFIX.mkdir(parents=True, exist_ok=True, mode=0o700)
    if PREFIX.is_symlink() or not PREFIX.is_dir():
        raise WindowsError("The Windows application folder is unavailable.")
    prefer_x11 = env.get("LUMINUX_WINDOWS_X11") == "1" and env.get("DISPLAY")
    backend = "x11,wayland" if prefer_x11 else "wayland,x11"
    marker = PREFIX / ".luminux-driver"
    lock = os.open(PREFIX / ".luminux-initialize", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WindowsError("Windows setup is in progress. Try again when it finishes.") from exc
        if (marker.is_file() and not marker.is_symlink() and marker.stat().st_size < 32
                and marker.read_bytes() == backend.encode() and (PREFIX / "user.reg").is_file()):
            return
        for command in ([WINEBOOT, "-i"], [WINE, "reg.exe", "add", r"HKCU\Software\Wine\Drivers",
                                           "/v", "Graphics", "/d", backend, "/f"]):
            result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, timeout=120,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=PREFIX)
            if result.returncode:
                raise WindowsError("Windows setup failed. Check free space and update Hangover in the App Store.")
        # Wine can defer the first registry write until its server exits.
        # Keep initialization serialized until a subsequent launch can
        # safely reuse the new drive, even after an immediate session stop.
        if not (PREFIX / "user.reg").is_file():
            wait = subprocess.run(["/usr/bin/wineserver", "-w"], env=env, timeout=60,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, cwd=PREFIX)
            if wait.returncode or not (PREFIX / "user.reg").is_file():
                raise WindowsError("Wine could not save its settings. Check available space and try again.")
        with tempfile.NamedTemporaryFile(dir=PREFIX, delete=False) as f:
            f.write(backend.encode())
        os.replace(f.name, marker)
    finally:
        os.close(lock)


def run_exe(path, env, started=None, approved=None):
    arch = pe_arch(path)
    info = approved if approved is not None else path.stat()

    def unchanged():
        current = path.stat()
        if (not os.path.samestat(info, current) or current.st_mtime_ns != info.st_mtime_ns
                or current.st_size != info.st_size or current.st_ctime_ns != info.st_ctime_ns):
            raise WindowsError("The file changed. Select the application again.")

    unchanged()
    initialize(env)
    if pe_arch(path) != arch:
        raise WindowsError("The application changed. Select it again.")
    unchanged()
    with subprocess.Popen([WINE, str(path)], cwd=path.parent, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as child:
        if started:
            started()
        return child.wait()


def chooser(selected=None, self_test=False):
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout,
                                 QLabel, QPushButton, QVBoxLayout)

    dialog = QDialog()
    dialog.setWindowTitle("Windows applications")
    dialog.resize(540, 350)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(12)
    heading = QLabel("Open a Windows application")
    heading.setStyleSheet("font-size: 20px; font-weight: 600")
    layout.addWidget(heading)
    layout.addWidget(QLabel("Hangover  ·  ARM64, x86 and x64"))
    file_label = QLabel()
    file_label.setTextFormat(Qt.TextFormat.PlainText)
    file_label.setWordWrap(True)
    file_label.setStyleSheet("padding: 14px; background: rgba(110,125,145,24); border-radius: 12px;")
    layout.addWidget(file_label, 1)
    row = QHBoxLayout()
    layout.addLayout(row)
    choose = QPushButton("Choose .exe…")
    installed = QPushButton("Browse drive C…")
    installed.setEnabled((PREFIX / "drive_c").is_dir())
    row.addWidget(choose)
    row.addWidget(installed)
    route, _ = graphics()
    label = {"adreno": "Adreno", "xclipse": "Xclipse"}.get(route)
    if label:
        layout.addWidget(QLabel(f"Graphics · Zink over {label} Vulkan requested"))
    cpu = QCheckBox("Use software rendering for this launch" if label else "Software rendering · Hardware Zink unavailable")
    cpu.setChecked(not label)
    cpu.setEnabled(bool(label))
    layout.addWidget(cpu)
    warning = QLabel("Only open apps you trust. Windows programs are not sandboxed. They can read and change your Linux files and shared data.")
    warning.setWordWrap(True)
    layout.addWidget(warning)
    footer = QHBoxLayout()
    footer.addStretch()
    cancel = QPushButton("Cancel")
    run = QPushButton("Open")
    run.setStyleSheet("QPushButton {background:#0964d4;color:white;border-radius:15px;"
                      "font-weight:600;padding:0 25px} QPushButton:disabled {background:#858995}")
    footer.addWidget(cancel)
    footer.addWidget(run)
    layout.addLayout(footer)
    for button in (choose, installed, cancel, run):
        button.setAutoDefault(False)
        button.setMinimumHeight(34)
    cancel.setDefault(True)
    dialog.choice = None

    def select(path):
        dialog.choice = None
        run.setEnabled(False)
        if path is None:
            file_label.setText("Select a Windows app or installer. Installed programs stay on drive C in this Linux system.")
            return
        try:
            arch = pe_arch(path)
            file_label.setText(f"{LABELS[arch]}\n{path}")
            dialog.choice = (path, arch, path.stat())
            run.setEnabled(True)
        except (OSError, WindowsError) as exc:
            report("unsupported")
            file_label.setText(str(exc) if isinstance(exc, WindowsError) else "Could not read this file. Choose a local .exe file.")

    def browse(folder):
        name, _ = QFileDialog.getOpenFileName(dialog, "Choose a Windows application", str(folder),
                                              "Windows applications (*.exe *.EXE *.Exe)")
        if name:
            select(Path(name))

    choose.clicked.connect(lambda: browse(Path.home()))
    installed.clicked.connect(lambda: browse(PREFIX / "drive_c"))
    run.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)
    select(selected)
    if self_test:
        def check():
            dialog.checked = dialog.isVisible() and choose.isEnabled() and not run.isEnabled()
            dialog.reject()
        QTimer.singleShot(500, check)
    accepted = dialog.exec()
    if self_test:
        if not getattr(dialog, "checked", False):
            raise RuntimeError("Windows chooser did not open correctly")
        print("Verified Windows chooser and close", route, flush=True)
    return (dialog.choice, cpu.isChecked()) if accepted else (None, False)


def launch(choice, cpu):
    from PyQt6.QtCore import QEventLoop, QThread, pyqtSignal, Qt
    from PyQt6.QtWidgets import QMessageBox, QProgressDialog
    path, arch, info = choice
    route, env = graphics(cpu)
    report("launching", route, arch)

    class Runner(QThread):
        opened = pyqtSignal()
        error = None

        def on_open(self):
            report("running", route, arch)
            self.opened.emit()

        def run(self):
            try:
                self.result = run_exe(path, env, self.on_open, approved=info)
                if self.result:
                    self.error = (f"The program exited with code {self.result}. Check for Hangover updates or "
                                  "try another graphics setting. Some Windows apps require unsupported features.")
            except WindowsError as exc:
                self.error = str(exc)
            except subprocess.TimeoutExpired:
                self.error = "Windows setup timed out. Check available storage and try again."
            except Exception:
                self.error = "Could not start Windows. Check the file and the Hangover installation."

    progress = QProgressDialog("Preparing Windows… The first launch can take a few minutes.", "", 0, 0)
    progress.setWindowTitle("Windows applications")
    progress.setCancelButton(None)
    progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    progress.setMinimumDuration(0)
    progress.show()
    task = Runner()
    loop = QEventLoop()
    task.opened.connect(progress.hide)
    task.finished.connect(loop.quit)
    task.start()
    loop.exec()
    task.wait()
    progress.close()
    if task.error:
        report("failed", route, arch)
        QMessageBox.warning(None, "Windows applications", task.error)
        return 1
    report("closed", route, arch)
    return 0


def main(args):
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication(["luminux-windows"])
    app.setDesktopFileName("luminux-windows")
    app.setQuitOnLastWindowClosed(False)
    if args == ["--self-test"]:
        chooser(self_test=True)
        return 0
    if not Path("/var/lib/luminux-windows/managed").is_file() or not all(
            os.access(p, os.X_OK) for p in (WINE, WINEBOOT)):
        report("missing")
        QMessageBox.information(None, "Windows applications", "Install Hangover from the Cutefish App Store first.")
        return 1
    if len(args) > 1 or (args and not args[0].startswith("/")):
        report("unsupported")
        QMessageBox.warning(None, "Windows applications", "Choose one local Windows .exe file.")
        return 1
    choice, cpu = chooser(Path(args[0]) if args else None)
    return launch(choice, cpu) if choice else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
