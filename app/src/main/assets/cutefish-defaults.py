#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish document associations for Files, the desktop and xdg-open."""
import configparser
from dataclasses import dataclass
import os
from pathlib import Path
import re
import resource
import shlex
import shutil
import subprocess
import sys
from urllib.parse import urlsplit, unquote

from PyQt6.QtCore import QIODevice, QMimeDatabase, QSaveFile, QSize, Qt
from PyQt6.QtGui import QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

CONFIG = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "mimeapps.list"
DATA = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
FILES = "/tmp/cutefish-filemanager"
BROWSER = "/tmp/luminux-browser"
STORE = "/tmp/luminux-store"
DEB_ENTRY = Path("/tmp/luminux-deb/applications/luminux-deb.desktop")
DEB_TYPES = ("application/vnd.debian.binary-package", "application/x-deb", "application/x-debian-package")
MAIL = "x-scheme-handler/mailto"
ARCHIVES = {"application/" + t for t in (
    "gzip", "vnd.rar", "x-7z-compressed", "x-bzip", "x-bzip-compressed-tar", "x-bzip2",
    "x-bzip2-compressed-tar", "x-compressed-tar", "x-lzma", "x-lzma-compressed-tar",
    "x-rar", "x-tar", "x-xz", "x-xz-compressed-tar", "x-zip-compressed", "x-zstd-compressed-tar",
    "zip", "zstd")}
PROGRAMS = {"application/x-desktop", "application/x-executable", "application/x-sharedlib",
            "application/x-iso9660-appimage", "application/vnd.appimage", "application/x-pie-executable"}
FONTS = {"font/ttf", "font/otf", "font/collection"}
SPECIAL = PROGRAMS | FONTS | {
    "application/octet-stream", "application/x-apple-app", "application/x-apple-diskimage",
    "application/vnd.microsoft.portable-executable", "application/x-ms-dos-executable",
    "application/x-msdownload", "application/x-msi", "application/x-ms-installer"}
COMMON = {"text/plain", "text/html", "text/markdown", "text/csv", "text/rtf", "text/calendar",
          "text/x-python", "text/x-csrc", "text/x-c++src", "text/css", "application/json",
          "application/pdf", "application/xml", "application/epub+zip", "application/zip",
          "application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint",
          "image/jpeg", "image/png", "image/svg+xml", "image/webp", "image/gif", "image/heic",
          "audio/mpeg", "audio/flac", "audio/ogg", "audio/x-wav", "video/mp4", "video/webm",
          "video/x-matroska", MAIL}
COMMON.update("application/vnd.openxmlformats-officedocument." + t for t in (
    "wordprocessingml.document", "spreadsheetml.sheet", "presentationml.presentation"))
COMMON.update("application/vnd.oasis.opendocument." + t for t in ("text", "spreadsheet", "presentation"))
MIME = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*")
ROLE = Qt.ItemDataRole.UserRole


def register_deb():
    # The private session directory is an XDG_DATA_DIRS fallback. Leave the
    # Home directory, custom launchers and explicit GIO choices untouched.
    apps = DEB_ENTRY.parent
    apps.parent.mkdir(mode=0o700)
    apps.mkdir(mode=0o700)
    associations = "".join(f"{kind}={DEB_ENTRY.name};\n" for kind in DEB_TYPES)
    DEB_ENTRY.write_text(
        "[Desktop Entry]\nType=Application\nName=App Store\nNoDisplay=true\nTerminal=false\n"
        "Icon=/opt/luminux-cutefish/current/store/luminux-store.svg\n"
        f"TryExec={STORE}\nExec={STORE} --deb %f\nMimeType={';'.join(DEB_TYPES)};\n")
    (apps / "mimeinfo.cache").write_text("[MIME Cache]\n" + associations)
    (apps / "mimeapps.list").write_text("[Default Applications]\n" + associations)


def canonical(kind):
    return QMimeDatabase().mimeTypeForName(kind).name() or kind


def names(kind):
    # Desktop files frequently advertise several aliases for one format.
    # The selected key must match the type detected by mimeTypeForFile.
    mime = QMimeDatabase().mimeTypeForName(kind)
    return (mime.name() or kind, *mime.aliases())


def preferences(path=None):
    # GIO also returns recommendations for unassigned types. Only the user's
    # explicit choices in the same list as System Settings should skip the UI.
    ini = configparser.RawConfigParser(delimiters=("=",), strict=False)
    try:
        ini.read(path or CONFIG, encoding="utf-8")
        return dict(ini["Default Applications"])
    except (KeyError, configparser.Error, UnicodeError):
        return {}


def deb_handlers(saved):
    # Respect explicit user defaults in XDG order, including older Homes.
    # A recommendation from gio mime alone is not evidence of a user choice.
    desktops = [name.lower() + "-mimeapps.list" for name in os.getenv("XDG_CURRENT_DESKTOP", "").split(":")
                if re.fullmatch(r"[A-Za-z0-9_.+-]+", name)]
    for folder in (CONFIG.parent, DATA / "applications"):
        for name in (*desktops, "mimeapps.list"):
            path = folder / name
            if path != CONFIG and not path.is_file():
                continue
            defaults = saved if path == CONFIG else preferences(path)
            for kind in DEB_TYPES:
                yield from filter(None, defaults.get(kind, "").split(";"))


def reset(types):
    # Preserve comments, associations, removed entries and all unrelated defaults.
    if not types or not all(MIME.fullmatch(t) for t in types):
        return False
    if not CONFIG.exists():
        return True
    if CONFIG.is_symlink() or not CONFIG.is_file():
        return False
    keys = {name.encode("ascii") for kind in types for name in names(kind) if MIME.fullmatch(name)}
    original = CONFIG.read_bytes()
    result = []
    section = False
    for line in original.splitlines(keepends=True):
        if line.strip().startswith(b"["):
            section = line.strip() == b"[Default Applications]"
        key = line.partition(b"=")[0].strip()
        if not (section and key in keys):
            result.append(line)
    modified = b"".join(result)
    if modified == original:
        return True
    out = QSaveFile(str(CONFIG))
    if not out.open(QIODevice.OpenModeFlag.WriteOnly):
        return False
    if out.write(modified) != len(modified) or CONFIG.read_bytes() != original:
        out.cancelWriting()
        return False
    return out.commit()


def save(kind, app_id):
    if not app_id:
        return reset([kind])
    kind = canonical(kind)
    result = subprocess.run(["/usr/bin/gio", "mime", kind, app_id], timeout=8,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    saved = preferences()
    if result.returncode or saved.get(kind, "").split(";")[0] != app_id:
        return False
    return kind not in DEB_TYPES or chosen(kind, installed(), saved) == app_id


@dataclass(frozen=True)
class App:
    path: Path
    name: str
    icon: str
    types: frozenset
    accepts_files: bool


def entry(path, deb_defaults=()):
    desktop = configparser.RawConfigParser(delimiters=("=",), strict=False)
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        return
    with path.open(encoding="utf-8") as data:
        desktop.read_file(data)
    group = desktop["Desktop Entry"]
    if group.get("Type") != "Application" or any(group.getboolean(k, False) for k in ("Hidden", "Terminal")):
        return
    # A saved handler may hide its launcher. Keep it scoped to packages and
    # apply the same executable and recursion checks as for visible handlers.
    hidden_deb = group.getboolean("NoDisplay", False) and path != DEB_ENTRY
    if hidden_deb and path.name not in deb_defaults:
        return
    if group.get("TryExec") and not shutil.which(group["TryExec"]):
        return
    # GIO expands field codes. Check the command for availability
    # and recursion, and never interpolate a file path into an Exec string.
    args = shlex.split(group.get("Exec", ""))
    if not args or not shutil.which(args[0]):
        return
    if (any(Path(arg).name in ("xdg-open", "luminux-defaults") for arg in args)
            or (Path(args[0]).name == "gio" and "open" in args) or "--no-sandbox" in args):
        return
    types = frozenset(filter(None, group.get("MimeType", "").split(";")))
    files = any(code in args for code in ("%u", "%U", "%f", "%F"))
    if not group.get("Name") or not (types or files):
        return
    if hidden_deb:
        if not files and types.isdisjoint(DEB_TYPES):
            return
        types, files = frozenset(DEB_TYPES), False
    return App(path, group["Name"], group.get("Icon", ""), types, files)


def installed():
    dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    deb_defaults = set(deb_handlers(preferences()))
    found, seen = {}, set()
    for root in (DATA, *map(Path, dirs)):
        if not root.is_absolute():
            continue
        for path in (root / "applications").glob("*.desktop"):
            key = path.name
            if key in seen or ";" in key or not key.isprintable():
                continue
            seen.add(key)
            try:
                app = entry(path, deb_defaults)
                if app:
                    found[key] = app
            except (OSError, KeyError, ValueError, configparser.Error):
                continue
    return found


def extractor():
    return App(Path(FILES), "Extract with Files", "folder", frozenset(), True)


def choices(kind, apps):
    mime = QMimeDatabase().mimeTypeForName(kind)
    matches = {kind, kind.partition("/")[0] + "/*", *mime.aliases()}
    primary, others = {}, {}
    for key, app in apps.items():
        if app.path == DEB_ENTRY and kind not in DEB_TYPES:
            continue
        if app.path.stem in ("cutefish-filemanager", "luminux-windows", "cutefish-reef"):
            continue
        if matches.intersection(app.types):
            primary[key] = app
        elif kind != MAIL and app.accepts_files:
            if mime.inherits("text/plain") and "text/plain" in app.types:
                primary[key] = app
            else:
                others[key] = app
    if kind in ARCHIVES and os.access(FILES, os.X_OK):
        primary["cutefish-filemanager.desktop"] = extractor()
    return primary, others


def chosen(kind, apps, saved):
    if kind == "application/octet-stream":
        return ""
    if kind in DEB_TYPES:
        for key in deb_handlers(saved):
            if key in apps:
                return key
        if DEB_ENTRY.name in apps and apps[DEB_ENTRY.name].path == DEB_ENTRY:
            return DEB_ENTRY.name
        return ""
    for name in names(kind):
        if name in saved:
            return next((key for key in saved[name].split(";") if key in apps), "")
    return ""


def label(text, heading=False):
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setWordWrap(True)
    if heading:
        widget.setStyleSheet("font-size:19px; font-weight:600")
    return widget


def dialog(title, width, height):
    win = QDialog()
    win.setWindowTitle(title)
    win.setStyleSheet("""
        QLineEdit, QListWidget { border: 1px solid palette(midlight); border-radius: 9px;
                                 background: palette(base); padding: 4px; }
        QLineEdit { padding: 7px 10px; }
        QLineEdit:focus, QListWidget:focus { border-color: palette(highlight); }
        QListWidget::item { padding-left: 7px; border-radius: 6px; }
        QListWidget::item:selected { background: #1764d7; color: white; }
        QPushButton { padding: 5px 13px; }
    """)
    screen = win.screen().availableGeometry()
    win.resize(min(width, screen.width()-40), min(height, screen.height()-60))
    layout = QVBoxLayout(win)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(10)
    return win, layout


def button(row, title, callback, primary=False):
    control = QPushButton(title)
    control.setAutoDefault(False)
    control.setMinimumHeight(34)
    if primary:
        control.setDefault(True)
        control.setStyleSheet("QPushButton:enabled {background: #1764d7; color:white; padding: 6px 15px; border-radius: 12px}")
    control.clicked.connect(callback)
    row.addWidget(control)
    return control


def description(kind):
    if kind == MAIL:
        return "Email links"
    mime = QMimeDatabase().mimeTypeForName(kind)
    suffixes = ", ".join(mime.globPatterns()[:3])
    return (mime.comment() or kind) + (f" ({suffixes})" if suffixes else "")


def pick(kind, apps, current, filename=None):
    editing = filename is None
    primary, others = choices(kind, apps)
    win, box = dialog("Default Apps" if editing else "Open With", 474, 446)
    box.addWidget(label("Choose an app for " + (description(kind) if editing else filename), True))
    box.addWidget(label(kind if editing else description(kind)))
    search = QLineEdit()
    search.setPlaceholderText("Search installed applications")
    search.setClearButtonEnabled(True)
    search.setAccessibleName("Search applications")
    box.addWidget(search)
    listing = QListWidget()
    listing.setAccessibleName("Installed applications")
    listing.setIconSize(QSize(28, 28))
    box.addWidget(listing, 1)
    empty = label("No matching application. Install a compatible app from the App Store.")
    box.addWidget(empty)
    show = QCheckBox("Show other installed applications")
    show.setChecked(not primary or current in others or kind == "application/octet-stream")
    show.setVisible(bool(others))
    box.addWidget(show)
    row = QHBoxLayout()
    box.addLayout(row)
    button(row, "Cancel", win.reject)
    row.addStretch()
    use_store = kind in DEB_TYPES and DEB_ENTRY.name in primary and primary[DEB_ENTRY.name].path == DEB_ENTRY
    if editing:
        button(row, "Use App Store" if use_store else "Ask first", lambda: win.done(3)).setEnabled(bool(current))
    else:
        once = button(row, "Open once", lambda: win.done(1), True)
    always = button(row, "Set default" if editing else "Always open", lambda: win.done(2), editing)
    always.setToolTip("Use this app next time (Ctrl+Enter)")
    if kind == "application/octet-stream":
        always.setVisible(False)
        show.setText("Unrecognized format. This choice applies only once.")
        show.setEnabled(False)

    def update():
        listing.clear()
        query = search.text().casefold()
        for group in (primary, others if show.isChecked() else {}):
            for key, app in sorted(group.items(), key=lambda pair: pair[1].name.casefold()):
                if query not in (app.name + " " + key).casefold():
                    continue
                icon = QIcon(app.icon) if app.icon.startswith("/") else QIcon.fromTheme(app.icon)
                item = QListWidgetItem(icon, app.name + ("   ·   Default" if current == key else ""), listing)
                item.setData(ROLE, key)
                item.setToolTip(key)
                item.setSizeHint(QSize(0, 40))
                if key == current:
                    listing.setCurrentItem(item)
        if listing.count() and listing.currentRow() < 0:
            listing.setCurrentRow(0)
        empty.setVisible(not listing.count())
        listing.setVisible(bool(listing.count()))
        always.setEnabled(bool(listing.count()) and kind != "application/octet-stream")
        if not editing:
            once.setEnabled(bool(listing.count()))

    update()
    search.textChanged.connect(update)
    show.toggled.connect(update)
    listing.itemActivated.connect(lambda _: win.done(2 if editing else 1))
    for code in ("Ctrl+Return", "Ctrl+Enter"):
        QShortcut(QKeySequence(code), win, activated=always.click)
    listing.setFocus()
    result = win.exec()
    if result == 3:
        return (DEB_ENTRY.name if use_store else ""), True
    if result not in (1, 2) or not listing.currentItem():
        return "", False
    return listing.currentItem().data(ROLE), result == 2


def manage():
    win, box = dialog("Default Apps", 600, 530)
    box.addWidget(label("Choose by file type", True))
    search = QLineEdit()
    search.setClearButtonEnabled(True)
    search.setPlaceholderText("Search file types, extensions or applications")
    search.setAccessibleName("Find a file type")
    box.addWidget(search)
    listing = QListWidget()
    listing.setAccessibleName("File types and default applications")
    listing.setIconSize(QSize(24, 24))
    box.addWidget(listing, 1)
    row = QHBoxLayout()
    box.addLayout(row)
    button(row, "Done", win.reject)
    row.addStretch()

    def filter_types():
        query = search.text().casefold().lstrip(".")
        for i in range(listing.count()):
            item = listing.item(i)
            item.setHidden(query not in item.data(ROLE + 1))
        listing.setCurrentItem(next((listing.item(i) for i in range(listing.count())
                                     if not listing.item(i).isHidden()), None))
        edit_button.setEnabled(listing.currentItem() is not None)

    def refresh():
        apps = installed()
        saved = preferences()
        types = COMMON | set(saved) | {kind for app in apps.values() for kind in app.types}
        listing.clear()
        for kind in {canonical(t) for t in types if MIME.fullmatch(t)}:
            if (kind in SPECIAL or
                    kind.startswith(("inode/", "x-content/")) or
                    (kind.startswith("x-scheme-handler/") and kind != MAIL)):
                continue
            app = apps.get(chosen(kind, apps, saved))
            if app and app.path.name == "cutefish-filemanager.desktop":
                app = extractor() if kind in ARCHIVES and os.access(FILES, os.X_OK) else None
            mime = QMimeDatabase().mimeTypeForName(kind)
            icon = QIcon.fromTheme(mime.iconName(), QIcon.fromTheme(mime.genericIconName()))
            title = description(kind) + "    ·    " + (app.name if app else "Ask first")
            item = QListWidgetItem(icon, title, listing)
            item.setToolTip(kind)
            item.setSizeHint(QSize(0, 42))
            item.setData(ROLE, kind)
            item.setData(ROLE + 1, " ".join((title, *names(kind), *mime.globPatterns())).casefold())
        listing.sortItems()
        filter_types()

    def edit():
        if not listing.currentItem():
            return
        kind = listing.currentItem().data(ROLE)
        apps = installed()
        primary, others = choices(kind, apps)
        key, commit = pick(kind, apps, chosen(kind, primary | others, preferences()))
        if commit:
            remember(kind, key)
            refresh()
            for i in range(listing.count()):
                if listing.item(i).data(ROLE) == kind and not listing.item(i).isHidden():
                    listing.setCurrentRow(i)
                    break

    edit_button = button(row, "Choose…", edit, True)
    search.textChanged.connect(filter_types)
    listing.itemActivated.connect(edit)
    refresh()
    search.setFocus()
    win.exec()


def remember(kind, key):
    try:
        if save(kind, key):
            return
    except (OSError, subprocess.SubprocessError):
        pass
    QMessageBox.warning(None, "Default Apps", "Couldn’t save your choice. Check that your Home folder is writable.")


def start(command):
    subprocess.Popen(command, cwd=Path.home(), start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def launch(key, app, targets):
    if app.path == DEB_ENTRY:
        for target in targets:
            start([STORE, "--deb", target])
        return True
    if key == "cutefish-filemanager.desktop":
        start([FILES, "--extract", *targets])
        return True
    # Chromium-family viewers must keep the same protection checks for
    # local HTML, PDF and image files as for the dock and Launchpad.
    import runpy
    browser = runpy.run_path(BROWSER) if os.access(BROWSER, os.X_OK) else {}
    name = app.path.stem
    name = browser.get("ALIASES", {}).get(name, name)
    if name in browser.get("BROWSERS", {}):
        start([BROWSER, "--browser=" + name, *(Path(path).as_uri() for path in targets)])
        return True
    return subprocess.run(["/usr/bin/gio", "launch", str(app.path), *targets],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12).returncode == 0


def open_group(kind, targets, force):
    apps = installed()
    primary, others = choices(kind, apps)
    available = primary | others
    key = chosen(kind, available, preferences())
    remember_choice = False
    if force or not key:
        name = "an email link" if kind == MAIL else Path(targets[0]).name
        if len(targets) > 1:
            name = f"{len(targets)} files"
        key, remember_choice = pick(kind, apps, key, name)
        if not key:
            return False
    if available[key].path == DEB_ENTRY and os.environ.get("LUMINUX_CATALOG_INSTALL") != "1":
        QMessageBox.warning(None, "App Store", "Use a Luminux Debian 13 installation and enable "
                            "“Trust this Cutefish desktop” to install Debian packages.")
        return False
    if not launch(key, available[key], targets):
        QMessageBox.warning(None, "Open With", "The application could not start. Choose another app in Default Apps.")
        return False
    if remember_choice:
        remember(kind, key)
    return True


def dispatch(targets, force=False):
    groups = {}
    database = QMimeDatabase()
    for target in targets:
        if any(c in target for c in "\0\r\n"):
            return 64
        url = urlsplit(target)
        if url.scheme in ("http", "https"):
            start([BROWSER, "--web", target])
            continue
        if url.scheme == "mailto":
            groups.setdefault(MAIL, []).append(target)
            continue
        if url.scheme == "file":
            if url.netloc not in ("", "localhost") or not url.path.startswith("/") or url.query or url.fragment:
                return 64
            target = unquote(url.path, errors="strict")
            if any(c in target for c in "\0\r\n"):
                return 64
        elif url.scheme:
            # Keep non-web protocols with their installed guest handler.
            if url.scheme in ("data", "javascript", "blob", "about"):
                return 64
            start(["/usr/bin/gio", "open", target])
            continue
        path = Path(target).absolute()
        if path.is_dir():
            start([FILES, str(path)])
            continue
        if not path.is_file():
            QMessageBox.warning(None, "Open With", "The file is missing or unavailable. Check its location and try again.")
            return 1
        if path.suffix.lower() == ".deb":
            # File names remain opaque argv elements. The Store independently
            # inspects the package contents and asks before any installation.
            groups.setdefault(DEB_TYPES[0], []).append(str(path))
            continue
        kind = database.mimeTypeForFile(str(path)).name()
        if path.suffix.lower() in (".exe", ".msi"):
            start(["/tmp/luminux-windows", str(path)])
        elif kind in PROGRAMS or path.suffix.lower() in (".desktop", ".appimage"):
            start([FILES, "--select", str(path)])
        elif path.suffix.lower() == ".dmg":
            start(["/tmp/luminux-reef", str(path)])
        elif kind in FONTS:
            start([FILES, str(path)])
        else:
            groups.setdefault(kind, []).append(str(path))
    status = 0
    for kind, files in groups.items():
        if not open_group(kind, files, force):
            status = 1
    return status


def main(args):
    if os.geteuid() == 0:
        return 64
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if args == ["--register-deb"] and Path(sys.argv[0]).name != "xdg-open":
        register_deb()
        return 0
    if Path(sys.argv[0]).name == "xdg-open":
        if args[:1] == ["--"]:
            args = args[1:]
        if len(args) != 1 or args[0].startswith("-"):
            return 64
        args = ["--open", *args]
    qt = QApplication.instance() or QApplication(["luminux-defaults"])
    qt.setDesktopFileName("cutefish-settings")
    QIcon.setThemeName("Cutefish")
    qt.setQuitOnLastWindowClosed(False)
    try:
        if args == ["--settings"]:
            manage()
            return 0
        if args[:1] == ["--reset"]:
            remember_reset = reset(args[1:])
            if not remember_reset:
                QMessageBox.warning(None, "Default Apps", "Couldn’t reset your choice. Check the settings file in Home.")
            return int(not remember_reset)
        if len(args) >= 2 and args[0] in ("--open", "--with") and all(args[1:]):
            return dispatch(args[1:], args[0] == "--with")
        return 64
    except (OSError, ValueError, subprocess.SubprocessError):
        QMessageBox.warning(None, "Default Apps", "Couldn’t complete this action. Check your files and installed applications.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
