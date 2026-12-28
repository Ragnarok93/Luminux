#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Luminux App Store. Only unpack the offline apps prepared by desktop setup."""
import argparse
import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path


BUNDLE = Path("/opt/luminux-cutefish/current")
STORE = BUNDLE / "store"
BIN = BUNDLE / "usr/bin"
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
APPS = DATA / "applications"
PRIVATE = DATA / "luminux-store"
MAX_APP = 128 * 1024 * 1024


@dataclass(frozen=True)
class App:
    id: str
    name: str
    description: str
    icon: str
    category: str = "Cutefish"
    bundled: bool = True

    @property
    def directory(self):
        return PRIVATE / self.id

    @property
    def launcher(self):
        return APPS / f"luminux-store-{self.id}.desktop"

    @property
    def binary(self):
        return BIN / ("cutefish-" + self.id) if self.bundled else self.directory / "app"

    @property
    def icon_path(self):
        if not self.bundled:
            for filename in ("icon.png", "icon.svg"):
                path = STORE / self.id / filename
                if path.is_file():
                    return str(path)
        return self.icon

    def entry(self):
        return (
            "[Desktop Entry]\nType=Application\n"
            f"Name={self.name}\nIcon={self.icon_path}\n"
            f"Exec={BIN}/luminux-store --open {self.id}\n"
            "Terminal=false\nOnlyShowIn=Cutefish;LXQt;\nCategories=Utility;\n"
        ).encode()


BUILTINS = (
    App("settings", "Settings", "Personalize your desktop.", "preferences-system"),
    App("filemanager", "Files", "Browse folders and manage files.", "system-file-manager"),
    App("clock", "Clock", "Check world times and set a timer.", "cutefish-clock"),
    App("calendar", "Calendar", "Plan your week and manage events.", "office-calendar"),
    App("calculator", "Calculator", "Make quick calculations.", "accessories-calculator"),
    App("text-editor", "Text Editor", "Read and write plain text.", "accessories-text-editor"),
    App("system-monitor", "System Monitor", "Inspect processes and memory usage.", "utilities-system-monitor"),
    App("terminal", "Terminal", "Run shell commands.", "utilities-terminal"),
    App("preview", "Preview", "View images and PDF documents.", "cutefish-preview"),
    App("video-player", "Video Player", "Play local videos.", "multimedia-video-player"),
)


def catalog():
    entries = json.loads((STORE / "catalog.json").read_text(encoding="utf8"))
    apps = {}
    reserved = {app.id for app in BUILTINS}
    for item in entries:
        key, name = item["id"], item["name"]
        icon = item.get("icon") or "applications-system"
        if (not re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,63}", key) or key in reserved or key in apps
                or not re.fullmatch(r"[A-Za-z0-9_+.-]{1,96}", icon)
                or not name or not name.isprintable() or "\\" in name):
            raise ValueError("Invalid app catalog")
        apps[key] = App(key, name, item.get("description", ""), icon, item.get("category", "Utilities"), False)
    apps.update((app.id, app) for app in BUILTINS if app.binary.is_file())
    return apps


class StoreError(Exception):
    pass


def directory(path, create=False):
    # Never follow symlinks in the user's install or launcher directories.
    if not path.is_absolute() or ".." in path.parts:
        raise StoreError("Choose a valid data directory.")
    for part in (*reversed(path.parents), path):
        if create:
            part.mkdir(mode=0o700, exist_ok=True)
        if os.path.islink(part) or not part.is_dir():
            raise StoreError("The store needs a regular data directory.")


def read_file(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise StoreError("Unexpected file in the app folder.")
        data = src.read(limit + 1)
        if len(data) != info.st_size:
            raise StoreError("The app changed while it was being read.")
        return data


def receipt(app, binary, entry):
    # Bind ownership to both files. A user-edited launcher belongs to the user.
    return (f"Luminux App Store 1\n{app.id}\n{hashlib.sha256(binary).hexdigest()}\n"
            f"{hashlib.sha256(entry).hexdigest()}\n").encode()


def verify(app):
    directory(app.directory)
    directory(APPS)
    try:
        entry = read_file(app.launcher, 4096)
        binary = read_file(app.binary, MAX_APP)
        recorded = read_file(app.directory / "receipt", 512)
    except OSError as error:
        raise StoreError("Could not verify this installation. Your files have been kept.") from error
    if not os.access(app.binary, os.X_OK) or recorded != receipt(app, binary, entry):
        raise StoreError("The app or launcher was modified. Your files have been kept.")


def install(app):
    directory(PRIVATE, True)
    directory(APPS, True)
    if os.path.lexists(app.directory) or os.path.lexists(app.launcher):
        verify(app)
        return
    binary = read_file(STORE / app.id / "app", MAX_APP)
    entry = app.entry()
    app.directory.mkdir(mode=0o700)
    created = []
    try:
        # Exclusive creation works on Android filesystems that reject hard links.
        # Publish the launcher last so the shell cannot open a partial install.
        for path, data, mode in ((app.binary, binary, 0o700),
                                 (app.directory / "receipt", receipt(app, binary, entry), 0o600),
                                 (app.launcher, entry, 0o600)):
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode), "wb") as dest:
                created.append(path)
                dest.write(data)
    except OSError:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        app.directory.rmdir()
        raise


def remove(app):
    if not os.path.lexists(app.directory) and not os.path.lexists(app.launcher):
        return
    verify(app)
    if set(os.listdir(app.directory)) != {"app", "receipt"}:
        raise StoreError("There are additional files in the app folder. Nothing was removed.")
    app.launcher.unlink()
    app.binary.unlink()
    (app.directory / "receipt").unlink()
    app.directory.rmdir()


def launch_args(app):
    if not app.bundled:
        verify(app)
    return str(app.binary), ["-m", "appearance"] if app.id == "settings" else []


def perform(app, action):
    if action == "open":
        executable, args = launch_args(app)
        os.execv(executable, [executable, *args])
    if app.bundled:
        raise StoreError("Bundled apps are managed by Cutefish setup.")
    if action == "install":
        install(app)
    elif action == "remove":
        remove(app)


def window(apps):
    from PyQt6.QtCore import Qt, QSettings, QThread, QProcess, QTimer
    from PyQt6.QtGui import QIcon, QKeySequence, QShortcut
    from PyQt6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit,
                                 QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

    class Transaction(QThread):
        def __init__(self, app, action):
            super().__init__()
            self.app, self.action, self.error = app, action, ""

        def run(self):
            try:
                if self.action == "open":
                    started, _ = QProcess.startDetached(*launch_args(self.app))
                    if not started:
                        raise StoreError(f"Could not open {self.app.name}.")
                else:
                    perform(self.app, self.action)
            except (OSError, StoreError) as error:
                self.error = str(error) if isinstance(error, StoreError) else error.strerror or "App operation failed."

    def label(text, style=""):
        widget = QLabel()
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setText(text)
        widget.setObjectName(style)
        return widget

    def row_icon(app):
        icon = QIcon(app.icon_path) if app.icon_path.startswith("/") else QIcon.fromTheme(app.icon_path)
        widget = label(app.name[:1], "badge")
        widget.setFixedSize(48, 48)
        widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if not icon.isNull():
            widget.setObjectName("icon")
            widget.setPixmap(icon.pixmap(46, 46))
        return widget

    class Store(QWidget):
        def __init__(self):
            super().__init__()
            self.job = None
            self.setObjectName("store")
            self.setWindowTitle("App Store")
            self.resize(816, 556)
            self.setMinimumSize(610, 380)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(24, 18, 24, 14)
            layout.setSpacing(12)
            header = QHBoxLayout()
            header.addWidget(label("App Store", "title"))
            header.addStretch()
            self.search = QLineEdit()
            self.search.setAccessibleName("Search apps")
            self.search.setPlaceholderText("Search apps")
            self.search.setClearButtonEnabled(True)
            self.search.setMinimumWidth(220)
            header.addWidget(self.search)
            layout.addLayout(header)
            tabs = QHBoxLayout()
            self.group = QButtonGroup(self)
            for index, name in enumerate(("Discover", "Installed", "Bundled")):
                button = QPushButton(name)
                button.setCheckable(True)
                button.setChecked(index == 0)
                self.group.addButton(button, index)
                tabs.addWidget(button)
            tabs.addStretch()
            tabs.addWidget(label("Offline catalog", "muted"))
            layout.addLayout(tabs)
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setFrameShape(QFrame.Shape.NoFrame)
            layout.addWidget(self.scroll, 1)
            self.status = label("Apps are installed for your account in this desktop.", "muted")
            self.status.setWordWrap(True)
            layout.addWidget(self.status)
            self.search.textChanged.connect(self.refresh)
            self.group.idClicked.connect(self.select_tab)
            QShortcut(QKeySequence.StandardKey.Find, self, activated=self.search.setFocus)
            QShortcut(QKeySequence.StandardKey.Refresh, self, activated=self.refresh)
            self.refresh()

        def select_tab(self):
            self.search.clear()
            self.refresh()

        def refresh(self):
            content = QWidget()
            rows = QVBoxLayout(content)
            rows.setContentsMargins(0, 0, 6, 0)
            rows.setSpacing(8)
            query = self.search.text().strip().casefold()
            tab = self.group.checkedId()
            for app in apps.values():
                installed = app.bundled or (app.binary.is_file() and app.launcher.is_file())
                if query not in f"{app.name} {app.category} {app.description} {app.id}".casefold():
                    continue
                if not query and ((tab == 0 and app.bundled) or (tab == 1 and not installed)
                                  or (tab == 2 and not app.bundled)):
                    continue
                card = QFrame()
                card.setObjectName("card")
                line = QHBoxLayout(card)
                line.setContentsMargins(16, 11, 16, 11)
                line.setSpacing(14)
                line.addWidget(row_icon(app))
                detail = QVBoxLayout()
                detail.setSpacing(4)
                title = QHBoxLayout()
                title.setSpacing(10)
                title.addWidget(label(app.name, "name"))
                title.addWidget(label(app.category, "muted"))
                title.addStretch()
                detail.addLayout(title)
                caption = label(app.description, "muted")
                caption.setWordWrap(True)
                detail.addWidget(caption)
                line.addLayout(detail, 1)
                if installed and not app.bundled:
                    line.addWidget(self.button(app, "Remove"))
                line.addWidget(self.button(app, "Open" if installed else "Install"))
                rows.addWidget(card)
            if rows.count() == 0:
                empty = label("No matching apps" if query else "No apps here yet", "muted")
                empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
                rows.addWidget(empty)
            rows.addStretch()
            self.scroll.setWidget(content)

        def button(self, app, action):
            button = QPushButton(action)
            button.setAccessibleName(f"{action} {app.name}")
            button.setObjectName("remove" if action == "Remove" else "primary")
            button.clicked.connect(lambda: self.request(app, action.lower()))
            return button

        def request(self, app, action):
            if self.job:
                return
            if action == "remove":
                choice = QMessageBox.question(self, f"Remove {app.name}?",
                    "This removes the app and its launcher. Your documents and preferences will be kept.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if choice != QMessageBox.StandardButton.Yes:
                    return
            progress = {"install": "Installing", "remove": "Removing", "open": "Opening"}
            self.status.setText(f"{progress[action]} {app.name}…")
            self.scroll.setEnabled(False)
            self.job = Transaction(app, action)
            self.job.finished.connect(self.completed)
            self.job.start()

        def completed(self):
            job, self.job = self.job, None
            self.scroll.setEnabled(True)
            if job.action != "open":
                position = self.scroll.verticalScrollBar().value()
                self.refresh()
                QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(position))
            result = {"install": "installed", "remove": "removed", "open": "launched"}
            self.status.setText(job.error or f"{job.app.name} {result[job.action]}")
            job.deleteLater()

        def closeEvent(self, event):
            if self.job:
                event.ignore()
            else:
                super().closeEvent(event)

    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("App Store")
    qt.setDesktopFileName("luminux-store")
    QIcon.setThemeName("Cutefish")
    qt.setWindowIcon(QIcon(str(STORE / "luminux-store.svg")))
    prefs = QSettings(str(Path.home() / ".config/cutefish/services.conf"), QSettings.Format.IniFormat)
    dark = prefs.value("Appearance/DarkMode", qt.palette().window().color().lightness() < 128, type=bool)
    if dark:
        bg, card, fg, muted, soft, accent, on, red = (
            "#1d1c23", "#2b2a34", "#f3f0fa", "#c7c3d5", "#403c50", "#c8b7ff", "#281650", "#ffb5b0")
    else:
        bg, card, fg, muted, soft, accent, on, red = (
            "#f4f3fa", "#ffffff", "#211d2b", "#605c70", "#e7e1f8", "#6445aa", "#ffffff", "#a52e31")
    qt.setStyleSheet(f"""
        QWidget {{ color:{fg}; font-size:14px; }}
        #store, QScrollArea, QScrollArea > QWidget > QWidget, QMessageBox {{ background:{bg}; }}
        #title {{ font-size:26px; font-weight:bold; }}
        #name {{ font-size:16px; font-weight:bold; }}
        #muted {{ color:{muted}; font-size:13px; }}
        #card {{ background:{card}; border-radius:16px; }}
        #badge {{ background:{soft}; color:{accent}; font-size:24px; border-radius:14px; }}
        QLineEdit, QPushButton {{ background:{card}; padding:7px 14px; min-height:20px;
            border:2px solid transparent; border-radius:16px; }}
        QPushButton {{ font-weight:bold; }}
        QPushButton:hover, QPushButton:checked {{ background:{soft}; color:{accent}; }}
        QPushButton#primary {{ background:{accent}; color:{on}; min-width:54px; }}
        QPushButton#remove {{ color:{red}; }}
        QLineEdit:focus, QPushButton:focus, QPushButton#primary:hover {{ border-color:{fg}; }}
    """)
    store = Store()
    store.show()
    return qt.exec()


def main():
    parser = argparse.ArgumentParser(description="Luminux offline desktop apps")
    actions = parser.add_mutually_exclusive_group()
    for action in ("install", "remove", "open"):
        actions.add_argument("--" + action, metavar="ID")
    args = parser.parse_args()
    try:
        apps = catalog()
        for action, key in vars(args).items():
            if key is not None:
                if key not in apps:
                    raise StoreError("Unknown app.")
                perform(apps[key], action)
                return 0
        return window(apps)
    except (StoreError, OSError, KeyError, TypeError, ValueError) as error:
        print(f"App Store: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
