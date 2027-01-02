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
MONO = Path("/usr/share/wine/mono/wine-mono-11.3.0")
TOOLS = {"Windows settings": "winecfg.exe", "Manage programs": "uninstaller.exe", "File explorer": "explorer.exe"}
STATUS = Path("/tmp/windows.status")
MACHINES = {0x014C: ("x86", 0x10B), 0x8664: ("x64", 0x20B), 0xAA64: ("arm64", 0x20B)}
LABELS = {"msi": "Windows Installer", "x86": "x86 · FEX", "x64": "x64 · FEX", "arm64": "ARM64"}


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
    if env is None:
        return route, None
    for name in ("WINEARCH", "WINESERVER", "WINELOADER", "WINEDLLPATH", "WINEPATH"):
        env.pop(name, None)
    # Wine Mono comes from a pinned, architecture-matched local runtime.
    # Disable Wine's unsolicited component downloads on older installations.
    overrides = "mshtml=" if mono_ready() else "mscoree,mshtml="
    env.update(WINEPREFIX=str(PREFIX), WINEDLLOVERRIDES=overrides, WINEDEBUG="-all",
               HODLL="libwow64fex.dll", HODLL64="libarm64ecfex.dll")
    return route, env


def mono_ready():
    return ((MONO / "support/winemono-support.msi").is_file() and
            all((MONO / f"bin/libmono-2.0-{cpu}.dll").is_file() for cpu in ("arm64", "x86", "x86_64")))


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
    mono_marker = PREFIX / (".luminux-" + MONO.name)
    refresh = mono_ready() and not mono_marker.is_file()
    lock = os.open(PREFIX / ".luminux-initialize", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WindowsError("Windows setup is in progress. Try again when it finishes.") from exc
        if (not refresh and marker.is_file() and not marker.is_symlink() and marker.stat().st_size < 32
                and marker.read_bytes() == backend.encode() and (PREFIX / "user.reg").is_file()):
            return
        # Refresh an older prefix in place. Users keep their drive C, registry and installed applications.
        boot = "-u" if refresh and (PREFIX / "user.reg").is_file() else "-i"
        for command in ([WINEBOOT, boot], [WINE, "reg.exe", "add", r"HKCU\Software\Wine\Drivers",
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
        if refresh:
            mono_marker.touch(exist_ok=False)
    finally:
        os.close(lock)


def file_kind(path):
    if path.suffix.lower() != ".msi":
        return pe_arch(path)
    # MSI uses an OLE compound file. Wine's Installer service validates the
    # database and requested actions. A matching header is no trust guarantee.
    if not path.is_absolute() or not path.is_file():
        raise WindowsError("Choose a local Windows Installer package.")
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NONBLOCK | os.O_NOFOLLOW)) as f:
        st = os.fstat(f.fileno())
        header = f.read(512)
        if (not stat.S_ISREG(st.st_mode) or len(header) != 512 or
                header[:8] != bytes.fromhex("d0cf11e0a1b11ae1") or
                header[28:30] != b"\xfe\xff" or header[32:34] != b"\x06\x00"):
            raise WindowsError("This file is not a complete Windows Installer package.")
        version, _, shift = struct.unpack_from("<HHH", header, 26)
        if (version, shift) not in ((3, 9), (4, 12)) or st.st_size < 2 << shift or st.st_size % (1 << shift):
            raise WindowsError("The Windows Installer package is incomplete.")
    return "msi"


def installed_programs():
    """Return local program images, never executing installer-created shortcuts."""
    drive = PREFIX / "drive_c"
    programs = []
    if drive.is_symlink() or not drive.is_dir():
        return programs
    roots = [drive / "Program Files", drive / "Program Files (x86)"]
    users = drive / "users"
    if users.is_dir() and not users.is_symlink():
        try:
            for user in users.iterdir():
                folder = user / "AppData/Local/Programs"
                if all(not p.is_symlink() for p in (user, folder.parent.parent, folder.parent)):
                    roots.append(folder)
        except OSError:
            pass
    visited = 0
    for root in roots:
        if root.is_symlink() or not root.is_dir():
            continue
        for folder, dirs, names in os.walk(root, followlinks=False):
            visited += 1
            if visited > 3000 or len(programs) >= 512:
                break
            if folder == str(root):
                dirs[:] = [d for d in dirs if d.casefold() not in (
                    "common files", "internet explorer", "windows nt", "windows media player")]
            if len(Path(folder).relative_to(root).parts) >= 6:
                dirs.clear()
            for name in names:
                if len(programs) >= 512:
                    break
                lower = name.casefold()
                if lower.endswith(".exe") and not lower.startswith(("unins", "uninst", "unwise")):
                    path = Path(folder) / name
                    if not path.is_symlink() and path.is_file():
                        programs.append(path)
    return sorted(programs, key=lambda p: (p.stem.casefold(), str(p)))


def check_identity(path, approved):
    current = path.lstat()
    if (not stat.S_ISREG(current.st_mode) or not os.path.samestat(approved, current)
            or current.st_mtime_ns != approved.st_mtime_ns or current.st_size != approved.st_size
            or current.st_ctime_ns != approved.st_ctime_ns):
        raise WindowsError("The file changed. Choose it again.")


def windows_path(path):
    """Use only the default Wine mappings, and reject ambiguous names."""
    if not path.is_absolute() or ".." in path.parts or any(c in str(path) for c in "\\:\r\n"):
        raise WindowsError("Choose a local file with a Windows-compatible name.")
    drive = PREFIX / "drive_c"
    if path.is_relative_to(drive):
        return "C:\\" + "\\".join(path.relative_to(drive).parts)
    if (PREFIX / "dosdevices/z:").resolve() != Path("/"):
        raise WindowsError("The Z drive is unavailable. Copy the file to drive C first.")
    return "Z:" + str(path).replace("/", "\\")


def execute(argv, cwd, env, started):
    with subprocess.Popen([WINE, *argv], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        if started:
            started()
        return child.wait()


def run_exe(path, env, started=None, approved=None, document=None):
    arch = pe_arch(path)
    info = approved if approved is not None else path.stat()
    check_identity(path, info)
    initialize(env)
    if pe_arch(path) != arch:
        raise WindowsError("The application changed. Choose it again.")
    check_identity(path, info)
    args = [str(path)]
    if document:
        file, identity = document
        check_identity(file, identity)
        args.append(windows_path(file))
    return execute(args, path.parent, env, started)


def run_msi(path, env, started=None, approved=None, uninstall=False, quiet=False):
    info = approved if approved is not None else path.stat()
    if file_kind(path) != "msi":
        raise WindowsError("Select a Windows Installer package.")
    check_identity(path, info)
    initialize(env)
    check_identity(path, info)
    args = ["msiexec.exe", "/x" if uninstall else "/i", windows_path(path)]
    if quiet:
        args.append("/qn")
    args.append("REBOOT=ReallySuppress")
    return execute(args, path.parent, env, started)


def run_tool(name, env, started=None):
    if name not in TOOLS:
        raise WindowsError("Choose a Windows utility.")
    initialize(env)
    return execute([TOOLS[name]], PREFIX / "drive_c", env, started)


def chooser(selected=None, self_test=False):
    from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
    from PyQt6.QtGui import QIcon, QPixmap
    from PyQt6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QMenu,
                                 QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                                 QVBoxLayout, QFrame)

    dialog = QDialog()
    dialog.setWindowTitle("Windows Apps")
    dialog.resize(724, 458)
    dialog.setStyleSheet("""
        QFrame#panel { background-color: rgba(105,125,150,15); border-radius: 14px; }
        QLineEdit, QListWidget { background: palette(base); border: 1px solid rgba(125,135,149,50);
                                  padding: 7px; border-radius: 10px; }
        QListWidget::item { padding: 7px; border-radius: 6px; }
        QListWidget::item:selected { color: white; background: #1567ca; }
        QPushButton { padding: 7px 13px; border-radius: 10px; border: 1px solid rgba(125,135,149,50);
                      background: rgba(115,135,155,18); }
        QPushButton:hover { background: rgba(82,135,205,42); }
        QPushButton:focus, QLineEdit:focus { border-color: #3587e6; }
        QPushButton::menu-indicator { subcontrol-position: right center; right: 7px; }
        QPushButton#primary:enabled { background: #0964d4; color: white; font-weight: 600; }
        QPushButton#primary:hover { background: #0857bd; }
        QPushButton:disabled { color: palette(mid); }
    """)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 18, 20, 16)
    layout.setSpacing(12)

    def text(value, style=None):
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        if style:
            label.setStyleSheet(style)
        return label

    def button(name, primary=False):
        widget = QPushButton(name)
        if primary:
            widget.setObjectName("primary")
        widget.setAutoDefault(False)
        widget.setMinimumHeight(34)
        return widget

    top = QHBoxLayout()
    layout.addLayout(top)
    art = QPixmap()
    art.loadFromData(b"""<svg xmlns="http://www.w3.org/2000/svg" width="88" height="88" viewBox="0 0 24 24">
        <defs><linearGradient id="dusk" x2=".4" y2="1">
          <stop stop-color="#6e99ff"/><stop offset="1" stop-color="#4743db"/>
        </linearGradient></defs>
        <rect width="24" height="24" rx="6" fill="url(#dusk)"/>
        <rect x="3" y="5" width="18" height="14" rx="2.5" fill="#fff"/>
        <path d="M3 8Q3 5 6 5H18Q21 5 21 8V9H3Z" fill="#dce8ff"/>
        <circle cx="5.75" cy="7" r=".8" fill="#536bf0"/>
        <circle cx="8.5" cy="7" r=".8" fill="#536bf0"/>
        <path d="M10 11L15.5 14L10 17Z" fill="#4743db" stroke="#4743db" stroke-linejoin="round"/>
    </svg>""", "SVG")
    if not art.isNull():
        badge = QLabel()
        dialog.setWindowIcon(QIcon(art))
        badge.setPixmap(art.scaledToWidth(38, Qt.TransformationMode.SmoothTransformation))
        top.addWidget(badge)
    top.addSpacing(4)
    top.addWidget(text("Windows Apps", "font-size: 21px; font-weight: 600"), 1)
    browse_c = button("Browse drive C…")
    browse_c.setEnabled((PREFIX / "drive_c").is_dir())
    top.addWidget(browse_c)
    tools = button("Tools")
    menu = QMenu(tools)
    tools.setMenu(menu)
    tools.setMinimumWidth(88)
    top.addWidget(tools)
    body = QHBoxLayout()
    layout.addLayout(body, 1)
    body.setSpacing(16)
    library = QVBoxLayout()
    body.addLayout(library, 4)
    library.addWidget(text("Installed programs", "font-weight: 600"))
    search = QLineEdit()
    search.setPlaceholderText("Search programs")
    search.setAccessibleName("Search installed programs")
    library.addWidget(search)
    programs = QListWidget()
    programs.setAccessibleName("Installed Windows programs")
    library.addWidget(programs, 1)
    panel = QFrame()
    panel.setObjectName("panel")
    body.addWidget(panel, 6)
    detail = QVBoxLayout(panel)
    detail.setContentsMargins(16, 15, 16, 15)
    detail.setSpacing(9)
    choose = button("Choose an .exe or .msi…", True)
    heading = text("", "font-size: 16px; font-weight: 600")
    detail.addWidget(heading)
    description = text("")
    description.setMaximumWidth(370)
    detail.addWidget(description)
    detail.addWidget(choose)
    attach = button("Open with a document…")
    detail.addWidget(attach)
    detail.addStretch()
    route, _ = graphics()
    gpu = {"adreno": "Adreno", "xclipse": "Xclipse"}.get(route)
    cpu = QCheckBox("Use software rendering" if gpu else "Software rendering")
    cpu.setChecked(not gpu)
    cpu.setVisible(bool(gpu))
    detail.addWidget(cpu)
    x11 = QCheckBox("Prefer X11 for older apps")
    x11.setVisible(bool(os.getenv("DISPLAY")))
    x11.setChecked(os.getenv("LUMINUX_WINDOWS_X11") == "1")
    detail.addWidget(x11)
    rendering = text("", "font-size: 12px")
    mono_text = "  ·  Wine Mono" if mono_ready() else "  ·  Check for Wine Mono updates"

    def update_rendering():
        value = "Software rendering" if not gpu or cpu.isChecked() else f"Zink over {gpu} requested"
        if gpu and not cpu.isChecked() and os.getenv("LUMINUX_CLIENT_GL") == "unverified":
            value += " · App frames unverified"
        rendering.setText(value + mono_text)

    cpu.toggled.connect(update_rendering)
    update_rendering()
    detail.addWidget(rendering)
    layout.addWidget(text("Only run software you trust. Windows programs can read and change your Linux files and shared data."))
    actions = QHBoxLayout()
    layout.addLayout(actions)
    actions.addWidget(text("Hangover  ·  ARM64, x86 and x64"), 1)
    cancel = button("Cancel")
    run = button("Open", True)
    actions.addWidget(cancel)
    actions.addWidget(run)
    dialog.choice = None
    dialog.document = None

    def select(path=None, tool=None):
        dialog.choice = None
        dialog.document = None
        description.setToolTip("")
        run.setEnabled(False)
        run.setText("Open")
        attach.hide()
        attach.setText("Open with a document…")
        choose.setText("Choose an .exe or .msi…" if not path and not tool else "Choose another file…")
        heading.setText("Open a program or installer")
        description.setText("Choose a Windows file or select an installed program. Open Tools to adjust display scaling, change the Windows version or remove a program.")
        if tool is not None:
            heading.setText(tool)
            description.setText({"Windows settings": "Change the Windows version, display scaling and application preferences.",
                                 "Manage programs": "Open Wine’s program manager to change or uninstall applications.",
                                 "File explorer": "Browse the Windows files and folders in this Linux installation."}[tool])
            dialog.choice = (tool, "tools", None)
        elif path is not None:
            try:
                stamp = path.lstat()
                arch = file_kind(path)
                check_identity(path, stamp)
                dialog.choice = (path, arch, stamp)
                heading.setText(LABELS[arch])
                description.setText(description.fontMetrics().elidedText(str(path), Qt.TextElideMode.ElideMiddle, 338))
                description.setToolTip(str(path))
                if arch == "msi":
                    run.setText("Install")
                else:
                    attach.show()
            except (OSError, WindowsError) as exc:
                report("unsupported")
                heading.setText("Unable to open file")
                description.setText(str(exc) if isinstance(exc, WindowsError) else "Choose a readable local Windows file.")
        run.setEnabled(dialog.choice is not None)

    def browse(folder):
        name, _ = QFileDialog.getOpenFileName(dialog, "Open a program or installer", str(folder),
                                              "Windows files (*.[eE][xX][eE] *.[mM][sS][iI])")
        if name:
            programs.clearSelection()
            select(Path(name))

    def select_document():
        if dialog.document:
            dialog.document = None
            attach.setText("Open with a document…")
            return
        name, _ = QFileDialog.getOpenFileName(dialog, "Choose a document", str(Path.home()))
        if name:
            file = Path(name)
            try:
                info = file.lstat()
                check_identity(file, info)
                dialog.document = (file, info)
                attach.setText("Remove  ·  " + attach.fontMetrics().elidedText(file.name, Qt.TextElideMode.ElideMiddle, 201))
            except (WindowsError, OSError):
                from PyQt6.QtWidgets import QMessageBox
                QMessageBox.warning(dialog, "Document unavailable", "Choose a local, regular file.")

    def filter_list(query):
        for i in range(programs.count()):
            item = programs.item(i)
            item.setHidden(query.casefold() not in item.text().casefold())

    class Scan(QThread):
        ready = pyqtSignal(list)

        def run(self):
            try:
                self.ready.emit(installed_programs())
            except OSError:
                self.ready.emit([])

    def populate(paths):
        programs.clear()
        if not paths:
            placeholder = QListWidgetItem("No programs found")
            placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
            programs.addItem(placeholder)
            return
        for path in paths:
            item = QListWidgetItem(QIcon.fromTheme("application-x-ms-dos-executable"), path.stem)
            item.setToolTip(str(path))
            item.setData(Qt.ItemDataRole.UserRole, path)
            programs.addItem(item)
        filter_list(search.text())

    def pick_tool(name):
        programs.clearSelection()
        select(tool=name)

    search.textChanged.connect(filter_list)
    programs.itemSelectionChanged.connect(lambda: select(programs.selectedItems()[0].data(Qt.ItemDataRole.UserRole))
                                          if programs.selectedItems() else None)
    for name in TOOLS:
        menu.addAction(name).triggered.connect(lambda checked=False, tool=name: pick_tool(tool))
    attach.clicked.connect(select_document)
    choose.clicked.connect(lambda: browse(Path.home()))
    browse_c.clicked.connect(lambda: browse(PREFIX / "drive_c"))
    run.clicked.connect(dialog.accept)
    cancel.clicked.connect(dialog.reject)
    select(selected)
    scan = Scan()
    scan.ready.connect(populate)
    scan.start()
    if self_test:
        def check():
            dialog.checked = dialog.isVisible() and choose.isEnabled() and not run.isEnabled()
            pick_tool("Windows settings")
            dialog.checked &= run.isEnabled() and dialog.choice[1] == "tools"
            dialog.reject()
        QTimer.singleShot(850, check)
    accepted = dialog.exec()
    scan.wait()
    if self_test:
        if not getattr(dialog, "checked", False):
            raise RuntimeError("Windows chooser did not open correctly")
        print("Verified Windows chooser and tools", route, flush=True)
    if accepted:
        return dialog.choice, cpu.isChecked(), x11.isChecked(), dialog.document
    return None


def launch(choice, cpu, prefer_x11=False, document=None):
    from PyQt6.QtCore import QEventLoop, QThread, pyqtSignal, Qt
    from PyQt6.QtWidgets import QMessageBox, QProgressDialog
    path, arch, info = choice
    route, env = graphics(cpu)
    if env is None:
        report("failed", route, arch)
        QMessageBox.warning(None, "Windows applications", "The session GPU driver is missing. Restart the desktop.")
        return 1
    env["LUMINUX_WINDOWS_X11"] = "1" if prefer_x11 else "0"
    report("launching", route, arch)

    class Runner(QThread):
        opened = pyqtSignal()
        error = None

        def on_open(self):
            report("running", route, arch)
            self.opened.emit()

        def run(self):
            try:
                if arch == "tools":
                    self.result = run_tool(path, env, self.on_open)
                elif arch == "msi":
                    self.result = run_msi(path, env, self.on_open, approved=info)
                else:
                    self.result = run_exe(path, env, self.on_open, approved=info, document=document)
                if self.result:
                    # Unix reports only the low byte of Windows exit codes.
                    self.error = (f"Wine returned status {self.result}. Check App Store updates and try "
                                  "software rendering. Some apps need Windows components unavailable in Wine.")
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
        QMessageBox.information(None, "Windows applications", "Open App Store → Cutefish → Windows Apps and select Install.")
        return 1
    if len(args) > 1 or (args and not args[0].startswith("/")):
        report("unsupported")
        QMessageBox.warning(None, "Windows applications", "Choose a local .exe or .msi file.")
        return 1
    options = chooser(Path(args[0]) if args else None)
    return launch(*options) if options else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
