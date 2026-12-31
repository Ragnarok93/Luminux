# SPDX-License-Identifier: GPL-3.0-or-later
"""The live Home is shared once. No active image is ever under that export."""
import contextlib
import fcntl
import gzip
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import tempfile
import time

BASE = Path("/opt/luminux-cutefish/kvm")
DISK = BASE / "workspace.ext4"
SIZE = 12 * 1024**3
BLOCK = 1024**2
PROFILES = ((2, 1536), (4, 2048), (6, 3072))
POLICY = Path.home() / ".config/luminux/virtualize-unsupported"


def owned(path, writable=False):
    flags = (os.O_RDWR if writable else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError("Expected a private workspace file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return os.fdopen(fd, "r+b" if writable else "rb")
    except BaseException:
        os.close(fd)
        raise


def check_disk(fd):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_size != SIZE or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077 or os.pread(fd, 2, 1080) != b'\x53\xef'):
        raise ValueError("Unexpected Linux disk. Keep the image for recovery.")


@contextlib.contextmanager
def locked():
    with os.fdopen(os.open(BASE / ".workspace.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def publish(stage, destination):
    if os.path.lexists(destination):
        raise FileExistsError("Destination exists")
    os.replace(stage, destination)
    fd = os.open(destination.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def disk():
    with locked():
        if not os.path.lexists(DISK):
            if shutil.disk_usage(BASE).free < 4 * 1024**3:
                raise OSError("Free 4 GiB for the workspace")
            with tempfile.TemporaryDirectory(dir=BASE) as tmp:
                image = Path(tmp) / "state"
                with image.open("xb") as f:
                    f.truncate(SIZE)
                    os.fchmod(f.fileno(), 0o600)
                subprocess.run(["/usr/sbin/mke2fs", "-q", "-t", "ext4", "-L", "luminux-system",
                                "-m", "0", "-E", "nodiscard", image], check=True, timeout=100)
                with owned(image) as f:
                    check_disk(f.fileno())
                    os.fsync(f.fileno())
                publish(image, DISK)
        with owned(DISK, True) as f:
            check_disk(f.fileno())
            yield f.fileno()


def stream(source, output, progress, sparse=False):
    digest = hashlib.sha256()
    zero = bytes(BLOCK)
    total = 0
    while total < SIZE:
        data = source.read(min(BLOCK, SIZE - total))
        if not data:
            raise ValueError("Incomplete workspace image")
        if output is not None:
            if sparse and data == zero:
                output.seek(len(data), os.SEEK_CUR)
            else:
                output.write(data)
        digest.update(data)
        total += len(data)
        progress(total)
    if source.read(1):
        raise ValueError("Oversized workspace image")
    if sparse:
        output.truncate(SIZE)
    return digest.digest()


def transfer(restore, archive, progress):
    # A stopped-disk migration. Re-read and verify both directions before
    # committing. Keep the previous disk on restore, independent of Home.
    with locked():
        directory = BASE if restore else archive.parent
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            out = Path(tmp) / "pending"
            with owned(archive if restore else DISK) as src, out.open("xb") as dst:
                os.fchmod(dst.fileno(), 0o600)
                if restore:
                    with gzip.GzipFile(fileobj=src, mode="rb") as source:
                        expected = stream(source, dst, progress, True)
                else:
                    check_disk(src.fileno())
                    with gzip.GzipFile(fileobj=dst, mode="wb", compresslevel=1) as target:
                        expected = stream(src, target, progress)
                dst.flush()
                os.fsync(dst.fileno())
            with owned(out) as verify:
                def step(n):
                    progress(n + SIZE)
                if restore:
                    check_disk(verify.fileno())
                    actual = stream(verify, None, step)
                else:
                    with gzip.GzipFile(fileobj=verify, mode="rb") as reader:
                        actual = stream(reader, None, step)
            if expected != actual:
                raise ValueError("The disk copy did not verify")
            if not restore:
                publish(out, archive)
                return
            previous = BASE / ("previous-" + secrets.token_hex(6) + ".ext4")
            if not os.path.lexists(DISK):
                publish(out, DISK)
                return
            # Both paths are on app-private internal storage. Never leave a
            # power-loss window in which a restart would create a fresh disk.
            import ctypes
            with owned(DISK, True) as old:
                check_disk(old.fileno())
                publish(out, previous)
                libc = ctypes.CDLL(None, use_errno=True)
                fd = os.open(BASE, os.O_DIRECTORY)
                try:
                    if libc.renameat2(fd, os.fsencode(previous.name), fd, os.fsencode(DISK.name), 2):
                        error = ctypes.get_errno()
                        previous.unlink()
                        raise OSError(error, os.strerror(error))
                    os.fsync(fd)
                finally:
                    os.close(fd)


def ui(parent, ready, launch):
    from PyQt6.QtCore import QProcess, QThread, pyqtSignal, Qt
    from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QComboBox, QCheckBox,
                                 QPushButton, QLabel, QProgressDialog, QFileDialog, QMessageBox)
    dialog = QDialog(parent)
    dialog.setWindowTitle("Linux workspace")
    layout = QVBoxLayout(dialog)
    dialog.setFixedWidth(490)
    def note(text):
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)
    if os.sysconf("SC_PAGE_SIZE") == 4096:
        note("Run trusted x86-64 Linux programs in Cutefish with FEX. They have your account’s access to files. No VM is required.")
        native = QHBoxLayout()
        layout.addLayout(native)

        def direct(setup):
            args = ["setup"]
            if not setup:
                name, _ = QFileDialog.getOpenFileName(dialog, "Run a trusted x86-64 Linux program", str(Path.home()))
                if not name:
                    return
                args = ["run", name]
            started, _ = QProcess.startDetached(
                "/opt/luminux-cutefish/current/usr/bin/cutefish-terminal",
                ["-e", "/usr/bin/python3", "-I", "/tmp/kvm_workspace.py", *args])
            if not started:
                QMessageBox.warning(dialog, "Direct FEX", "Install the Cutefish terminal and retry.")

        for title, setup in (("Set up direct FEX", True), ("Run x86-64 file…", False)):
            button = QPushButton(title)
            button.clicked.connect(lambda _, setup=setup: direct(setup))
            native.addWidget(button)
    else:
        note("Direct FEX needs 4 KiB pages. Use the workspace below for x86-64 programs.")
    note("Open a full Debian system for Flatpak, Snap, containers and x86-64 packages.")
    note("The private 12 GiB disk grows as needed. Keep 4 GiB free for first boot. Files in Home are live in both systems. Only run trusted apps.")
    if not ready:
        note("Install or rebuild the image under KVM browser… first. Rebuilding keeps your workspace disk.")
    cpu = QComboBox()
    cpu.setAccessibleName("Workspace resources")
    for count, ram in PROFILES:
        cpu.addItem(f"{count} virtual CPUs · {ram / 1024:g} GiB")
    cpu.setCurrentIndex(1)
    layout.addWidget(cpu)
    import kvm_payload
    payload = QComboBox()
    payload.setAccessibleName("Open an installed ARM64 application in the workspace")
    payload.addItem("Apps dashboard only", "")
    if ready:
        for key, title in kvm_payload.available().items():
            payload.addItem("Apps dashboard + " + title, key)
    layout.addWidget(payload)
    gpu = QCheckBox("Try virtual GPU acceleration")
    windows = QCheckBox("Show Wayland apps in Cutefish · may share clipboard")
    route = QCheckBox("Use KVM for supported AI apps missing a native sandbox")
    route.setChecked(POLICY.is_file())
    for option in (gpu, windows, route):
        layout.addWidget(option)
    def change_route(checked):
        try:
            POLICY.parent.mkdir(parents=True, exist_ok=True)
            if checked:
                with POLICY.open("xb") as f:
                    f.write(b"1")
            else:
                POLICY.unlink(missing_ok=True)
        except OSError:
            route.blockSignals(True)
            route.setChecked(POLICY.is_file())
            route.blockSignals(False)
            QMessageBox.warning(dialog, "Routing", "Couldn’t save the routing preference.")
    route.toggled.connect(change_route)
    note("Transfer a stopped disk through Home. Keep the archive private. Back up Home files separately.")
    actions = QHBoxLayout()
    layout.addLayout(actions)

    def move(restore):
        if restore:
            name, _ = QFileDialog.getOpenFileName(dialog, "Choose your own trusted disk", str(Path.home()), "Linux disk (*.ext4.gz)")
            if not name or QMessageBox.question(dialog, "Restore this disk?",
                    "Only use your own trusted backups. The guest can change Home. The previous disk will be kept internally.",
                    defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            archive = Path(name)
        else:
            archive = Path.home() / ("Luminux-" + time.strftime("%Y%m%d-%H%M%S") + ".ext4.gz")
        class Copy(QThread):
            updated = pyqtSignal(int)
            error = None
            def run(self):
                def update(n):
                    if self.isInterruptionRequested():
                        raise InterruptedError()
                    if n % (16*BLOCK) == 0:
                        self.updated.emit(n // BLOCK)
                try:
                    transfer(restore, archive, update)
                except InterruptedError:
                    self.error = "Transfer cancelled. The source is intact."
                except Exception:
                    self.error = "Couldn’t transfer the disk. Stop the guest and check free space, storage and the file."
        task = Copy(dialog)
        wait = QProgressDialog("Copying and verifying the disk…", "Cancel", 0, 2*SIZE//BLOCK, dialog)
        wait.setWindowModality(Qt.WindowModality.WindowModal)
        wait.setAutoClose(False)
        wait.setAutoReset(False)
        wait.canceled.connect(task.requestInterruption)
        task.updated.connect(wait.setValue)
        task.finished.connect(wait.accept)
        task.start()
        wait.exec()
        if task.isRunning():
            task.requestInterruption()
            wait.setLabelText("Stopping safely…")
            wait.setCancelButton(None)
            wait.exec()
        task.wait()
        QMessageBox.information(dialog, "Linux workspace", task.error or
            ("Restored and verified." if restore else f"Verified in Home as {archive.name}"))
    for caption, action in (("Export", lambda: move(False)), ("Restore", lambda: move(True)), ("Close", dialog.reject), ("Start", dialog.accept)):
        button = QPushButton(caption)
        button.setEnabled((caption == "Close" or ready) and (caption != "Export" or DISK.is_file()))
        button.clicked.connect(action)
        actions.addWidget(button)
    if dialog.exec() and ready:
        key = f"system-{cpu.currentIndex()}-{int(gpu.isChecked())}-{int(windows.isChecked())}"
        if payload.currentData():
            key += "/" + payload.currentData()
        if not launch("", key):
            QMessageBox.warning(parent, "Linux workspace", "Couldn’t start the workspace. Restart Cutefish and retry.")


if __name__ == "__main__":
    # Keep terminal output visible for both setup and short-lived programs.
    import sys
    if not (sys.argv[1:] == ["setup"] or (len(sys.argv) == 3 and sys.argv[1] == "run")):
        sys.exit(64)
    env = os.environ.copy()
    for var in ("LD_PRELOAD", "LD_LIBRARY_PATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
        env.pop(var, None)
    result = subprocess.call(["/usr/bin/python3", "-I", "/tmp/native_fex.py", *sys.argv[1:]], env=env)
    if sys.stdin.isatty():
        with contextlib.suppress(EOFError):
            input("Press Enter to close…")
    sys.exit(result)
