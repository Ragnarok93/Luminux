#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Luminux App Store. Browse Debian packages and manage local applications."""
import argparse
import configparser
import contextlib
import functools
import sqlite3
import subprocess
import tarfile
import tempfile
import hashlib
import json
import os
import re
import runpy
import shutil
import stat
import sys
import time
from dataclasses import dataclass, replace
from itertools import chain
from pathlib import Path


BUNDLE = Path("/opt/luminux-cutefish/current")
STORE = BUNDLE / "store"
BIN = BUNDLE / "usr/bin"
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
APPS = DATA / "applications"
PRIVATE = DATA / "luminux-store"
MAX_APP = 128 * 1024 * 1024
REEF = "cutefish-reef"
REEF_LAUNCHER = "/tmp/luminux-reef"
REEF_INFO = Path("/var/lib/luminux-reef/versions")
HANGOVER = "hangover-wine"
HANGOVER_LAUNCHER = "/tmp/luminux-windows"
HANGOVER_INFO = Path("/var/lib/luminux-windows/versions")
HANGOVER_PACKAGES = {HANGOVER, "hangover-libarm64ecfex", "hangover-libwow64fex", "hangover-wowbox64"}
# The Android worker fetches these two runtimes outside the Debian index.
# Only their fixed package IDs can request that path.
RUNTIMES = {REEF: REEF_LAUNCHER, HANGOVER: HANGOVER_LAUNCHER}
BROWSERS = {
    "chromium": "Chromium",
    "brave-browser": "Brave",
    "brave-browser-beta": "Brave Beta",
    "brave-browser-nightly": "Brave Nightly",
    "vivaldi-stable": "Vivaldi",
    "vivaldi-snapshot": "Vivaldi Snapshot",
}
BRAVE_ICON = Path(__file__).resolve().with_name("brave.svg")

# The APK stages these alongside the live Store. The on-disk index
# builder and old preview bundles still work without the release table.
ARTCRAFT_FILE = Path(__file__).resolve().with_name("artcraft.py")
ARTCRAFT = runpy.run_path(str(ARTCRAFT_FILE))["RELEASES"] if ARTCRAFT_FILE.is_file() else {}
ARTCRAFT_LAUNCHER = ARTCRAFT_FILE.with_name("artcraft_launch.py")
ARTCRAFT_INSTALL = "install-artcraft-"
ARTCRAFT_INFO = Path("/var/lib/luminux-artcraft/versions")
ARTCRAFT_DOWNLOADS = {f"artcraft-{i}" for i in range(101)}
DEB_FILE = Path(__file__).resolve().with_name("deb_installer.py")
DEB = runpy.run_path(str(DEB_FILE)) if DEB_FILE.is_file() else None
DEB_INSTALL = "install-debfile-"
MENU_HELPER = Path("/tmp/menu_integration.py")
MENU_STATES = {"Native", "Fully integrated", "Partially integrated", "Unsupported", "Integration failed"}

# Only the session copy of the Store has the APK's coding manager. Index
# rebuilds and older installation bundles can operate independently.
CODING_MANAGER = Path(__file__).resolve().with_name("coding_tools.py")
REAPER_MANAGER = Path(__file__).resolve().with_name("reaper_store.py")
REAPER = "cockos:reaper"
CODING_DEPS = "install-luminux-coding-deps"
KVM_INSTALL = "install-luminux-kvm"
CODING = {
    "chatgpt": ("OpenAI", "Chat with ChatGPT.",
                "Open chatgpt.com in its own Firefox window. For coding projects, install OpenAI Codex separately."),
    "deepseek": ("DeepSeek", "Chat with DeepSeek on the web.",
                 "Add a shortcut to chat.deepseek.com. Sign in on the provider’s website."),
    "gemini": ("Google", "Open Gemini on the web.",
               "Add a shortcut to gemini.google.com. Use your Google account on the website."),
    "grok": ("xAI", "Chat with Grok on the web.",
             "Add a shortcut to grok.com. Sign in on the provider’s website."),
    "perplexity": ("Perplexity", "Search and ask questions on the web.",
                   "Add a shortcut to www.perplexity.ai. Sign in on the provider’s website."),
    "t3": ("T3 Tools · GitHub", "Local workspace for coding agents.",
           "T3 Code opens a dedicated Firefox window using the server included in your existing package. "
           "Keep pairing links private and choose Supervised permissions."),
    "t3-web": ("T3 Tools · GitHub", "Local workspace for coding agents.",
               "Install the standalone T3 server. The workspace opens in its own Firefox window. "
               "Keep pairing links private and choose Supervised permissions."),
    "codex": ("OpenAI · npm", "ChatGPT coding assistant in Cutefish.",
              "Choose a Git project. Sign in using a browser or a device code. Each message starts read-only "
              "unless you allow edits. Codex needs Linux namespaces for sandboxed commands. "
              "Choose Terminal to use the Codex CLI directly."),
    "antigravity": ("Google", "Open Antigravity’s cloud workspace.",
                    "Open antigravity.google.com in its own Firefox window. "
                    "Install Antigravity CLI separately for the agy command."),
    "freebuff-desktop": ("Codebuff", "Use Freebuff’s online coding workspace.",
                         "Open freebuff.com/app in its own Firefox window. "
                         "Install Freebuff separately to run the freebuff command in Terminal."),
    "claude-desktop": ("Anthropic", "Chat and work with Claude.",
                       "Open claude.ai in its own Firefox window. "
                       "Install Claude Code separately for local coding projects."),
    "opencode-desktop": ("OpenCode · GitHub", "Use OpenCode in a desktop window.",
                         "Choose a provider in the OpenCode desktop app. Install OpenCode under Terminal tools "
                         "if you also want the opencode command on your path."),
    "agy": ("Google", "Run Antigravity from Terminal with agy.",
            "Install Google’s ARM64 command-line agent. Choose Terminal to launch agy directly."),
    "claude": ("Anthropic · npm", "Use Claude Code in a Linux terminal.",
               "Sign in with Anthropic when prompted. Review terminal commands and file changes."),
    "opencode": ("OpenCode · npm", "Work with a choice of AI providers in a Linux terminal.",
                 "Choose a provider and sign in from OpenCode."),
    "freebuff": ("Codebuff", "Use the Freebuff CLI in a Linux terminal.",
                 "Terminal runs the freebuff command. "
                 "Review the files you want to share with the coding agent."),
}


@functools.lru_cache(maxsize=1)
def coding_manager():
    if not CODING_MANAGER.is_file():
        return None
    sys.path.insert(0, str(CODING_MANAGER.parent))
    try:
        import coding_tools
        return coding_tools
    finally:
        del sys.path[0]


@dataclass(frozen=True)
class Tool:
    key: str
    latest: str
    automatic: bool
    busy: bool
    message: str
    desktop: bool
    terminal: bool
    opens: str
    web: bool
    chat: bool
    shortcut: bool


# Built from the guest's APT lists. Package names never become shell code.
INDEX = STORE / "debian.sqlite3"
INDEX_VERSION = 1
INDEX_HINT = "Run Install Cutefish preview in Luminux to update the ARM64 catalog."
SAFE_PACKAGE = re.compile(r"[a-z0-9][a-z0-9.+-]{0,78}[a-z0-9]")
FEATURED = {
    "Internet": """firefox-esr Firefox ESR
chromium Chromium
thunderbird Thunderbird
filezilla FileZilla
transmission-gtk Transmission
qbittorrent qBittorrent
remmina Remmina
epiphany-browser GNOME Web
geary Geary
liferea Liferea
pidgin Pidgin
evolution Evolution
falkon Falkon
gajim Gajim""",
    "Productivity": """libreoffice-writer LibreOffice Writer
libreoffice-calc LibreOffice Calc
libreoffice-impress LibreOffice Impress
libreoffice-draw LibreOffice Draw
libreoffice-math LibreOffice Math
abiword AbiWord
gnumeric Gnumeric
okular Okular
evince Evince
xournalpp Xournal++
zim Zim
ghostwriter Ghostwriter
calibre Calibre
keepassxc KeePassXC
gnucash GnuCash
simple-scan Document Scanner
scribus Scribus
pdfarranger PDF Arranger
foliate Foliate""",
    "Graphics": """inkscape Inkscape
krita Krita
blender Blender
gimp GIMP
darktable darktable
rawtherapee RawTherapee
mypaint MyPaint
gwenview Gwenview
shotwell Shotwell
digikam digiKam
kolourpaint KolourPaint
tuxpaint Tux Paint
freecad FreeCAD
imagemagick ImageMagick
drawing Drawing""",
    "Audio & Video": """vlc VLC
audacity Audacity
kdenlive Kdenlive
shotcut Shotcut
mpv mpv
rhythmbox Rhythmbox
elisa Elisa
strawberry Strawberry
lmms LMMS
handbrake HandBrake
ffmpeg FFmpeg
easytag EasyTAG
soundconverter Sound Converter
celluloid Celluloid
ardour Ardour
parole Parole
openshot-qt OpenShot""",
    "Development": """geany Geany
kate Kate
gitg Gitg
thonny Thonny
qtcreator Qt Creator
gedit Text Editor
meld Meld
sqlitebrowser DB Browser for SQLite
git Git
vim Vim
neovim Neovim
idle IDLE
emacs-gtk GNU Emacs
codeblocks Code::Blocks
kdevelop KDevelop
mousepad Mousepad
godot3 Godot""",
    "Education": """stellarium Stellarium
marble Marble
gcompris-qt GCompris
kalzium Kalzium
kstars KStars
kgeography KGeography
octave GNU Octave
speedcrunch SpeedCrunch
wxmaxima wxMaxima
step Step
anki Anki
klavaro Klavaro""",
    "Games": """wesnoth Battle for Wesnoth
supertux SuperTux
supertuxkart SuperTuxKart
openttd OpenTTD
0ad 0 A.D.
gnome-chess Chess
gnome-sudoku Sudoku
gnome-mines Mines
aisleriot AisleRiot
gnome-mahjongg Mahjongg
neverball Neverball
hedgewars Hedgewars
frozen-bubble Frozen Bubble
quadrapassel Quadrapassel
lbreakouthd LBreakoutHD
extremetuxracer Extreme Tux Racer""",
    "Utilities": """ark Ark
file-roller Archive Manager
qterminal QTerminal
tilix Tilix
thunar Thunar
dolphin Dolphin
pcmanfm-qt PCManFM-Qt
baobab Disk Usage Analyzer
kcalc KCalc
gnome-calculator Calculator
gnome-system-monitor System Monitor
htop htop
btop btop
mc Midnight Commander
nano GNU nano
tmux tmux
gcolor3 Color Picker
catfish Catfish
kcharselect KCharSelect""",
}
PICKS = {line.split(" ", 1)[0]: (line.split(" ", 1)[1], category)
         for category, group in FEATURED.items() for line in group.splitlines()}
LEAD = ("firefox-esr", "libreoffice-writer", "inkscape", "vlc", "krita",
        "chromium", "thunderbird", "blender", "audacity", "gimp")


def package_rows(lines):
    values = {}
    for line in chain(lines, ("\n",)):
        if line == "\n":
            name = values.get("Package", "")
            # APT may also offer architecture-independent packages and foreign
            # architectures. Only ARM64 binaries are Store install targets.
            if (SAFE_PACKAGE.fullmatch(name) and values.get("Architecture") == "arm64"
                    and re.fullmatch(r"[0-9a-fA-F]{64}", values.get("SHA256", ""))
                    and values.get("Filename", "").endswith("_arm64.deb")
                    and values.get("Size", "").isdigit() and values.get("Version")):
                yield (name, values["Version"][:112], values.get("Section", "")[:64],
                       values.get("Description", name)[:300], int(values["Size"]), values["Architecture"])
            values.clear()
        elif not line.startswith((" ", "\t")):
            key, _, value = line.partition(": ")
            if key in ("Package", "Architecture", "Version", "Section", "Description",
                       "Filename", "Size", "SHA256"):
                values[key] = value.strip()


def write_packages(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=MEMORY")
        db.execute("CREATE TABLE packages(name TEXT PRIMARY KEY, version TEXT, section TEXT,"
                   " summary TEXT, bytes INTEGER, architecture TEXT NOT NULL CHECK(architecture='arm64')) WITHOUT ROWID")
        with subprocess.Popen(["apt-cache", "-o", "APT::Architecture=arm64", "dumpavail"], stdout=subprocess.PIPE,
                              encoding="utf-8", errors="replace", env=dict(os.environ, LC_ALL="C")) as proc:
            db.executemany("INSERT OR REPLACE INTO packages VALUES (?,?,?,?,?,?)", package_rows(proc.stdout))
            if proc.wait():
                raise StoreError("Could not read the guest APT index.")
        count = db.execute("SELECT count(*) FROM packages").fetchone()[0]
        if not count:
            raise StoreError("No ARM64 packages found. Refresh packages and retry.")
        db.execute(f"PRAGMA user_version={INDEX_VERSION}")
        db.commit()
        return count


def build_index(root, refresh=False):
    # Publish only a complete index. Readers and interrupted refreshes keep
    # the previous version, and no journal sidecars are needed at runtime.
    target = Path(root)
    with tempfile.NamedTemporaryFile(dir=target, delete=False) as f:
        temporary = Path(f.name)
    try:
        count = write_packages(temporary)
        temporary.chmod(0o644)
        temporary.replace(target / "debian.sqlite3")
    finally:
        temporary.unlink(missing_ok=True)
    if refresh:
        print(f"Updated App Store with {count} Debian ARM64 packages.")
        return
    icons = target / "icons"
    icons.mkdir()
    # Use Debian's artwork for search results as well as the featured apps.
    # Limit storage and derive every output name from a valid package ID.
    remaining = 24 * 1024 * 1024
    saved = 0
    for archive in Path("/var/lib/apt/lists").glob("*_dep11_icons-64x64.tar.gz"):
        if archive.is_symlink() or archive.stat().st_size > 32 * 1024 * 1024:
            continue
        try:
            with tarfile.open(archive, "r|gz") as source:
                for member in source:
                    key = member.name.removeprefix("./").partition("_")[0]
                    if (not SAFE_PACKAGE.fullmatch(key) or not member.isfile() or not member.name.endswith(".png")
                            or not 32 <= member.size <= min(131072, remaining) or saved >= 4096):
                        continue
                    icon = icons / (key + ".png")
                    if icon.exists():
                        continue
                    data = source.extractfile(member).read(member.size)
                    if (data[:8] == b"\x89PNG\r\n\x1a\n" and
                            all(0 < int.from_bytes(data[i:i+4], "big") <= 128 for i in (16, 20))):
                        icon.write_bytes(data)
                        remaining -= len(data)
                        saved += 1
        except (tarfile.TarError, EOFError, OSError):
            continue
    print(f"Indexed {count} Debian ARM64 packages and {saved} application icons.")


@functools.lru_cache(maxsize=1)
def installed_versions():
    rows = subprocess.check_output(["dpkg-query", "-W",
        "-f=${Package} ${Architecture} ${db:Status-Status} ${Version}\n"], text=True, timeout=15)
    versions = {}
    for line in rows.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[1] in ("arm64", "all") and parts[2] == "installed":
            versions[parts[0]] = (parts[1], parts[3])
    return versions


@functools.lru_cache(maxsize=1)
def installed_packages():
    return {key for key, (arch, _) in installed_versions().items() if arch == "arm64"}


def desktop_launcher(path):
    # Only the main group describes the app. A secondary action may use
    # a terminal or have its own Exec without being a standalone launcher.
    desktop = configparser.RawConfigParser(delimiters=("=",), strict=False)
    try:
        with path.open(encoding="utf-8", errors="replace") as source:
            desktop.read_file(source)
        entry = desktop["Desktop Entry"]
    except (OSError, KeyError, configparser.Error):
        return False
    if entry.get("Type") != "Application" or any(
            entry.get(key, "").lower() == "true" for key in ("Hidden", "NoDisplay", "Terminal")):
        return False
    if entry.get("TryExec") and not shutil.which(entry["TryExec"]):
        return False
    return bool(entry.get("Exec")) or entry.get("DBusActivatable", "").lower() == "true"


def launcher_for(package):
    fallback = None
    for suffix in ("", ":arm64"):
        entries = Path("/var/lib/dpkg/info") / (package + suffix + ".list")
        try:
            filenames = entries.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for filename in filenames:
            path = Path(filename)
            if path.parent != Path("/usr/share/applications") or path.suffix != ".desktop" or not path.is_file():
                continue
            if desktop_launcher(path):
                if path.stem.casefold() == package:
                    return str(path)
                fallback = fallback or str(path)
    return fallback


def from_row(row):
    key, version, section, summary, size, architecture = row
    name, category = (BROWSERS[key], "Internet") if key in BROWSERS else PICKS.get(key, (key, "Debian"))
    return App(key, name, summary, key, category, False, True, version, size, section,
               architecture=architecture)


@contextlib.contextmanager
def package_db():
    # The 0.7.97 index omitted architecture. Do not guess, even for installed
    # apps. Offline and bundled apps remain usable until the index is rebuilt.
    if not INDEX.is_file():
        yield None
        return
    with contextlib.closing(sqlite3.connect(INDEX.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        yield db if db.execute("PRAGMA user_version").fetchone()[0] == INDEX_VERSION else None


def repository(query=None):
    with package_db() as db:
        if db is None:
            return []
        if query is None:
            featured = {r[0]: from_row(r) for r in db.execute(
                "SELECT * FROM packages WHERE architecture='arm64' AND name IN (" +
                ",".join("?" for _ in PICKS) + ")", tuple(PICKS))}
            return [featured[key] for key in dict.fromkeys((*LEAD, *PICKS)) if key in featured]
        key = query.strip().casefold()[:96]
        if len(key) < 2:
            return []
        rows = db.execute("""SELECT * FROM packages
            WHERE architecture='arm64' AND (instr(name, ?1) OR instr(lower(summary), ?1))
            ORDER BY name=?1 DESC, instr(name, ?1)=1 DESC, instr(name, ?1)>0 DESC, length(name), name
            LIMIT 48""", (key,))
        return [from_row(row) for row in rows]


@functools.lru_cache(maxsize=1)
def installed_desktop_apps():
    # Include GUI apps installed via search or apt, without listing every
    # dependency on the Installed page or scanning package files at startup.
    with package_db() as db:
        if db is None:
            return []
        result = subprocess.run(["dpkg-query", "-S", "/usr/share/applications/*.desktop"],
                                capture_output=True, text=True, timeout=20)
        packages = {line.partition(":")[0] for line in result.stdout.splitlines()}
        found = []
        for name in sorted(packages & installed_packages()):
            row = db.execute("SELECT * FROM packages WHERE architecture='arm64' AND name=?", (name,)).fetchone()
            if row and launcher_for(name):
                found.append(from_row(row))
        return found


OFFICE = {"libreoffice", "libreoffice-writer", "libreoffice-calc", "libreoffice-impress",
          "libreoffice-draw", "libreoffice-math", "libreoffice-base"}


def needs_office_backend(app):
    # Older minimal installations could have a desktop entry but only
    # LibreOffice's X11 backend. Don't interfere with another working VCL.
    return (app.repo and app.id in OFFICE and app.installed and os.environ.get("WAYLAND_DISPLAY")
            and not os.environ.get("DISPLAY") and installed_packages().isdisjoint({
                "libreoffice-gtk3", "libreoffice-gtk4", "libreoffice-qt5", "libreoffice-qt6",
                "libreoffice-kf5", "libreoffice-kf6"}))


def request_install(app):
    if app.artcraft and os.environ.get("LUMINUX_CATALOG_INSTALL") == "1":
        return send_request(ARTCRAFT_INSTALL + app.id)
    if (os.environ.get("LUMINUX_CATALOG_INSTALL") != "1" or not SAFE_PACKAGE.fullmatch(app.id)
            or (app.id not in RUNTIMES and app.id != "brave-browser"
                and not any(row.id == app.id for row in repository(app.id)))):
        raise StoreError("This package must be installed from the terminal.")
    send_request("install-" + app.id)


SCHEDULED = {"reef-update", "windows-update", "runtimes-update"}
OPERATIONS = SCHEDULED | {"check", "update", "auto-on", "auto-off"}
BRAVE_INSTALL = "install-brave-browser"
BRAVE_PROGRESS = {
    "brave-repo": "Checking Brave’s signed repository…",
    "brave-download": "Downloading and verifying Brave for ARM64…",
    "brave-package": "Preparing the Brave package for Cutefish…",
    "brave-install": "Installing Brave and its Debian dependencies…",
    "brave-verify": "Checking the installed browser and launcher…",
}
BRAVE_ERRORS = {
    "brave-start-failed": "Brave installer couldn’t start. Restart Cutefish and retry.",
    "brave-refresh-failed": "Debian refresh failed before Brave. Check your connection and clock.",
    "brave-repo-failed": "Couldn’t verify Brave’s repository. Check your connection and clock.",
    "brave-download-failed": "Brave download or verification failed. Retry on a stable connection.",
    "brave-package-failed": "Couldn’t prepare Brave. Check free space and retry.",
    "brave-install-failed": "Debian couldn’t install Brave. Check for updates and retry.",
    "brave-verify-failed": "Couldn’t verify the installed browser. Check Brave under Installed.",
    "brave-index-failed": "Catalog refresh failed after Brave setup. Choose Check for updates.",
}
ACTIVE_PHASES = {"reef", "windows", "confirm", "verify", "refresh", "install", "upgrade", "index", *BRAVE_PROGRESS,
                 *ARTCRAFT_DOWNLOADS}
RESULT_PHASES = {"done", "cancelled", "failed", "busy", "offline", "space", "artcraft-invalid",
                 "deb-invalid", "deb-blocked", *BRAVE_ERRORS}


def is_install(operation):
    if operation.startswith(DEB_INSTALL):
        return bool(re.fullmatch("[0-9a-f]{64}", operation[len(DEB_INSTALL):]))
    return operation.startswith("install-") and bool(SAFE_PACKAGE.fullmatch(operation[8:]))


def send_request(operation):
    # No content, commands, intents, or URLs cross the session boundary.
    if os.environ.get("LUMINUX_CATALOG_INSTALL") != "1":
        raise StoreError("Use the terminal to manage packages on this imported system.")
    if operation in OPERATIONS - SCHEDULED:
        operation = "store-" + operation
    elif not is_install(operation):
        raise StoreError("Unknown package operation.")
    path = "/tmp/luminux-" + operation + ".request"
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size or info.st_nlink != 1:
            raise StoreError("Could not request the package operation.")
    finally:
        os.close(fd)


@dataclass(frozen=True)
class PackageStatus:
    seq: int
    action: str
    phase: str
    automatic: bool


def package_status():
    try:
        data = read_file("/tmp/luminux-store.status", 160).decode("ascii")
        seq, action, phase, auto = data.split()
        if not seq.isdigit() or len(seq) > 20 or auto not in ("on", "off"):
            return None
        if phase.startswith("brave-") and action != BRAVE_INSTALL:
            return None
        if phase in {"verify", "deb-invalid", "deb-blocked"} and not action.startswith(DEB_INSTALL):
            return None
        if phase.startswith("artcraft-") and (not action.startswith(ARTCRAFT_INSTALL)
                                             or action[len(ARTCRAFT_INSTALL):] not in ARTCRAFT):
            return None
        # Darling shares the Android queue and update preference. Only the
        # Mac app chooser can request it or show detailed download progress.
        if action == "darling":
            if re.fullmatch(r"download(?:[0-9]|[1-9][0-9]|100)", phase):
                phase = "refresh"
            elif phase == "expired":
                phase = "failed"
            elif phase not in RESULT_PHASES | {"confirm", "refresh"}:
                return None
        elif (not (action in OPERATIONS or action == "none" or is_install(action))
              or phase not in ACTIVE_PHASES | RESULT_PHASES | {"idle"}):
            return None
        return PackageStatus(int(seq), action, phase, auto == "on")
    except (StoreError, OSError, ValueError):
        pass
    return None


def operation_message(status):
    if status.action == BRAVE_INSTALL:
        if status.phase in BRAVE_PROGRESS:
            return BRAVE_PROGRESS[status.phase]
        if status.phase in BRAVE_ERRORS:
            return BRAVE_ERRORS[status.phase]
        if status.phase == "space":
            return "Free at least 2 GiB on this device and try installing Brave again."
    if status.action == "darling":
        return {
            "confirm": "Preparing the Darling download…",
            "refresh": "Downloading and verifying Darling…",
            "done": "Darling download complete.",
            "cancelled": "Darling download cancelled.",
            "busy": "Another package operation is running. Try Darling setup again when it finishes.",
        }.get(status.phase, "Darling download failed. Check setup in Reef.")
    if status.action == KVM_INSTALL:
        hint = {
            "install": "Setting up app compatibility. Keep Luminux open while packages are verified and unpacked…",
            "space": "Free 5 GiB of internal storage before setting up app compatibility.",
            "failed": "App compatibility setup failed. Check Debian updates and storage, then retry.",
            "done": "Compatibility is ready. Open the app or start a fresh sign-in.",
        }.get(status.phase)
        if hint:
            return hint
    name = status.action[8:] if is_install(status.action) else ""
    if status.action.startswith(DEB_INSTALL):
        name = "the local package"
        hint = {
            "verify": "Checking the local package against the reviewed file…",
            "deb-invalid": "Package unavailable or changed. Reopen the original .deb file.",
            "deb-blocked": "Check the installed version, package holds and Debian package state.",
            "failed": "Installation failed. Check dependencies and available space, then retry.",
            "done": "Installation complete. Find the package in Installed.",
        }.get(status.phase)
        if hint:
            return hint
    elif status.action.startswith(ARTCRAFT_INSTALL) and (release := ARTCRAFT.get(status.action[len(ARTCRAFT_INSTALL):])):
        name = release.name
        if status.phase in ARTCRAFT_DOWNLOADS:
            return f"Downloading {name}  ·  {status.phase.split('-')[1]}% of {release.size / 1048576:.1f} MiB"
        if status.phase == "artcraft-invalid":
            return f"Couldn’t verify {name}. Check for a Luminux update and retry."
        if status.phase == "space":
            return f"Free at least 2 GiB on this device and try installing {name} again."
    elif name == HANGOVER:
        name = "Windows Apps"
    elif status.action == BRAVE_INSTALL:
        name = "Brave"
    elif status.action == CODING_DEPS:
        name = "AI app dependencies"
    done = {"reef-update": "Reef update finished.", "windows-update": "Windows Apps update finished.",
            "runtimes-update": "Reef and Windows Apps updates finished.", "check": "Package lists refreshed.", "update": "Update finished. Reopen updated apps to use their new versions.",
            "auto-on": "Daily updates are on.", "auto-off": "Daily updates are off."}
    return {
        "confirm": "Preparing the package operation…",
        "refresh": f"Checking repositories for {name}…" if name else "Refreshing Debian package lists…",
        "install": f"Installing {name or 'packages'} and dependencies…",
        "reef": "Checking signed Reef packages…" if status.action == "check" else "Verifying and installing Reef components…",
        "windows": "Checking Windows Apps…" if status.action == "check" else "Verifying Windows Apps, Wine Mono and desktop libraries…",
        "upgrade": "Updating installed Debian packages…",
        "index": "Refreshing the App Store catalog…",
        "done": done.get(status.action, f"Installed {name}."),
        "cancelled": "Package request cancelled.",
        "failed": "Package operation failed. Check for updates and try again.",
        "busy": "Another package operation is running. Try again when it finishes.",
        "offline": "Couldn’t reach the repository. Check your connection and retry.",
        "space": "Free space on this device and try again.",
    }.get(status.phase, "")


def update_plan():
    # Match the worker's APT resolver. Comparing version strings misses
    # Debian epochs, held packages, pinning and required dependencies.
    with tempfile.NamedTemporaryFile(mode="w") as config:
        config.write('APT::Architecture "arm64";\n#clear APT::Architectures;\nAPT::Architectures { "arm64"; };\n')
        config.flush()
        result = subprocess.run(
            ["apt-get", "-s", "--no-remove", "--no-install-recommends", "--with-new-pkgs", "upgrade"],
            capture_output=True, text=True, timeout=60, check=True, errors="replace",
            env=dict(os.environ, LC_ALL="C", APT_CONFIG=config.name))
    items = []
    shared = 0
    for line in result.stdout.splitlines():
        if not line.startswith("Inst "):
            continue
        found = re.match(r"Inst ([a-z0-9.+-]+)(?::(?:arm64|all))? (?:\[([^\]]+)\] )?"
                         r"\((\S+) .*\[(arm64|all)\]\)", line)
        if not found:
            raise StoreError("Unable to read the Debian update plan.")
        name, previous, version, architecture = found.groups()
        if architecture == "all":
            shared += 1
        else:
            items.append((name, previous, version))
    for runtime, info, allowed in (
        ("brave-browser", Path("/var/lib/luminux-brave/versions"), {"brave-browser"}),
        (REEF, REEF_INFO, {REEF, "cutefish-webkit", "cutefish-toolkit"}),
        (HANGOVER, HANGOVER_INFO, HANGOVER_PACKAGES | {"wine-mono"}),
    ):
        if runtime not in installed_packages() or not info.is_file():
            continue
        for line in read_file(info, 4096, allow_empty=True).decode("ascii").splitlines():
            package, old, new = line.split()
            if package in allowed and not any(p[0] == package for p in items):
                items.append((package, "" if old == "-" else old, new))
    if ARTCRAFT_INFO.is_file():
        for line in read_file(ARTCRAFT_INFO, 4096, allow_empty=True).decode("ascii").splitlines():
            key, old, new = line.split()
            if (key in ARTCRAFT and installed_versions().get(key) == ("arm64", old)
                    and not any(p[0] == key for p in items)):
                items.append((key, old, new))
    return sorted(items), shared


@dataclass(frozen=True)
class App:
    id: str
    name: str
    description: str
    icon: str
    category: str = "Cutefish"
    bundled: bool = True
    repo: bool = False
    version: str = ""
    size: int = 0
    section: str = ""
    details: str = ""
    architecture: str = ""
    tool: Tool | None = None
    local_deb: bool = False
    reaper_latest: str = ""
    reaper_automatic: bool = True
    reapertino: bool = False

    @property
    def artcraft(self):
        return ARTCRAFT.get(self.id) if self.repo and self.category == "ArtCraft" else None

    @property
    def source(self):
        if self.id == REAPER:
            return "Cockos · ARM64"
        if self.local_deb:
            return f"Local .deb · {self.architecture.upper()}"
        if self.artcraft:
            return "ArtCraft · GitHub · ARM64"
        if self.tool:
            return CODING[self.tool.key][0] + (" · Firefox web app" if self.tool.chat else " · ARM64")
        if self.id == REEF:
            return "Cutefish Reef · ARM64"
        if self.id == HANGOVER:
            return "Hangover · ARM64"
        if self.repo and self.id in BROWSERS and self.id != "chromium":
            return f"{self.id} · {self.architecture.upper()}"
        return f"Debian 13 · {self.architecture.upper()}" if self.repo else ("Cutefish" if self.bundled else "Offline")

    def matches(self, query):
        # Receipt IDs retain their legacy prefix, but a search for coding
        # should not turn up every chat shortcut.
        key = self.tool.key if self.tool and not query.startswith("coding:") else self.id
        keywords = f"{self.name} {key} {self.category} {self.description}"
        if self.artcraft:
            keywords += f" Adobe {self.artcraft.counterpart} {self.artcraft.category}"
        if self.tool:
            keywords += f" {self.source} AI"
            keywords += " chat web" if self.tool.chat else " coding tools"
            if self.tool.key == "antigravity":
                keywords += " coding"
            if self.tool.desktop:
                keywords += " desktop GUI"
            if self.tool.terminal:
                keywords += " terminal CLI"
        return query in keywords.casefold()

    @property
    def installed(self):
        if self.id == REAPER:
            return bool(self.version)
        if self.local_deb:
            return True  # Only populated from an installed dpkg record.
        if self.tool:
            return bool(self.version or self.tool.shortcut)
        if self.id == HANGOVER:
            return HANGOVER_INFO.with_name("managed").is_file() and HANGOVER_PACKAGES <= installed_packages() and all(
                os.access(f"/usr/bin/{tool}", os.X_OK) for tool in ("wine", "wineboot", "wineserver"))
        if self.repo:
            return self.id in installed_packages()
        return self.bundled or (self.binary.is_file() and self.launcher.is_file())

    @property
    def has_package(self):
        return bool(self.tool and not self.tool.web and self.version)

    @property
    def can_open(self):
        if self.id in RUNTIMES:
            return Path(RUNTIMES[self.id]).is_file()
        return not self.repo or bool(launcher_for(self.id))

    @property
    def directory(self):
        return PRIVATE / self.id

    @property
    def launcher(self):
        if self.id == REAPER:
            return APPS / "reaper.desktop"
        return APPS / f"luminux-store-{self.id}.desktop"

    @property
    def binary(self):
        return BIN / ("cutefish-" + self.id) if self.bundled else self.directory / "app"

    @property
    def icon_path(self):
        if self.tool or self.artcraft or self.id == REAPER:
            return self.icon
        if self.repo:
            # The signed third-party package has no Debian AppStream art.
            # The same local lion is available before and after installation.
            if self.id == "brave-browser" and BRAVE_ICON.is_file():
                return str(BRAVE_ICON)
            icon = STORE / "icons" / (self.id + ".png")
            return str(icon) if icon.is_file() else self.icon
        if not self.bundled:
            for filename in ("icon.png", "icon.svg"):
                path = STORE / self.id / filename
                if path.is_file():
                    return str(path)
        return self.icon

    def entry(self):
        if self.id == REAPER:
            return reaper_manager()["ENTRY"]
        return (
            "[Desktop Entry]\nType=Application\n"
            f"Name={self.name}\nIcon={self.icon_path}\n"
            f"Exec={BIN}/luminux-store --open {self.id}\n"
            "Terminal=false\nOnlyShowIn=Cutefish;LXQt;\nCategories=Utility;\n"
        ).encode()


BUILTINS = (
    App("settings", "Settings", "Personalize your desktop.", "preferences-system"),
    App("filemanager", "Files", "Browse files and add folders to Favorites.", "system-file-manager"),
    App("clock", "Clock", "Check world times and set a timer.", "cutefish-clock"),
    App("calendar", "Calendar", "Plan your week and manage events.", "office-calendar"),
    App("calculator", "Calculator", "Make quick calculations.", "accessories-calculator"),
    App("text-editor", "Text Editor", "Read and write plain text.", "accessories-text-editor"),
    App("system-monitor", "System Monitor", "Inspect processes, CPU, memory, network, disk and GPU activity.", "utilities-system-monitor"),
    App("terminal", "Terminal", "Run shell commands.", "utilities-terminal"),
    App("preview", "Preview", "View images and PDF documents.", "cutefish-preview"),
    App("video-player", "Video Player", "Play local videos.", "multimedia-video-player"),
)


def sync_artcraft():
    # Package maintenance uses a different /tmp. Apply the adapter here as
    # the desktop user on completion, during registry refresh and before Open.
    if ARTCRAFT_LAUNCHER == Path("/tmp/artcraft_launch.py") and ARTCRAFT_LAUNCHER.is_file():
        runpy.run_path(str(ARTCRAFT_LAUNCHER))["sync"]()


def menu_session():
    # Package maintenance also runs the Store for index updates, as guest
    # root and with a different /tmp. Only the desktop user owns this policy.
    return os.geteuid() != 0 and os.getenv("WAYLAND_DISPLAY") == "cutefish-0" and MENU_HELPER.is_file()


def sync_menus():
    """Called only from a worker, never from the Qt or compositor event loop."""
    if menu_session():
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["/usr/bin/python3", "-I", str(MENU_HELPER), "sync"], timeout=30,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def menu_desktop_id(app):
    # Match the exact entry opened by the Store. One .deb can contain
    # several independent apps. Never infer a match from the display name.
    if app.tool:
        return coding_manager().launcher(app.tool.key).name
    if app.id in RUNTIMES:
        return REEF + ".desktop" if app.id == REEF else "luminux-windows.desktop"
    if app.repo:
        desktop = launcher_for(app.id)
        return Path(desktop).name if desktop else None
    return f"cutefish-{app.id}.desktop" if app.bundled else app.launcher.name


def menu_details(data, desktop):
    result = json.loads(data)
    if not isinstance(result, dict) or type(result.get("automatic")) is not bool or not isinstance(result.get("apps"), list):
        raise ValueError("Invalid menu policy")
    records = [r for r in result["apps"] if isinstance(r, dict) and r.get("id") == desktop]
    if not records:
        return "No integration profile yet. Reapply in App Integration.", None
    row = records[0]
    if (len(records) != 1 or row.get("status") not in MENU_STATES or type(row.get("enabled")) is not bool
            or not isinstance(row.get("reason"), str) or not isinstance(row.get("toolkit"), str)):
        raise ValueError("Invalid menu profile")
    parts = [row["status"], row["toolkit"]]
    if not result["automatic"]:
        parts.append("Automatic integration is off")
    elif not row["enabled"]:
        parts.append("Off for this app")
    summary = "  ·  ".join(part for part in parts if part)
    return summary + ("\n" + row["reason"] if row["reason"] else ""), row["enabled"]


def artcraft_catalog():
    trusted = os.environ.get("LUMINUX_CATALOG_INSTALL") == "1"
    apps = {}
    for key, release in ARTCRAFT.items():
        if not trusted and key not in installed_packages():
            continue
        icon = ARTCRAFT_FILE.parent / "artcraft-icons" / (key + ".png")
        installed = installed_versions().get(key) if key in installed_packages() else None
        apps[key] = App(key, release.name, release.summary, str(icon), "ArtCraft",
                        bundled=False, repo=True, architecture="arm64",
                        version=installed[1] if installed else release.version,
                        size=0 if installed else release.size,
                        details=release.summary + " This independent, early release from ArtCraft "
                        "runs directly on Linux ARM64. With global menus enabled, Luminux downloads a separate "
                        "unofficial editor when a verified match is available. Disable global menus for this app "
                        "to use the publisher build.")
    return apps


def coding_catalog():
    # Read only small local receipts. Network checks run in a separate process.
    manager = coding_manager()
    result = {}
    if manager:
        for key in manager.TOOLS:
            state = manager.status(key)
            _, summary, details = CODING[key]
            # A companion affects Open only. Install, Remove and updates
            # must always refer to this tool's own receipt.
            terminal = key in manager.AGENTS
            preferred = manager.preferred(key) if state.get("version") else key
            tool = Tool(key, state.get("latest", ""), state.get("automatic", False),
                        state.get("busy", False), state.get("progress") or state.get("message", ""),
                        desktop=not terminal or key == "codex", terminal=terminal,
                        web=key in manager.WEB_APPS, chat=key in manager.CHAT_URLS,
                        shortcut=state.get("shortcut", False),
                        opens=manager.TOOLS[manager.desktop_key(preferred)] if terminal and preferred != key else "")
            # A separate namespace prevents collisions with Debian and offline IDs.
            ident = "coding:" + key
            result[ident] = App(ident, manager.TOOLS[manager.desktop_key(key)], summary, str(manager.icon_path(key)),
                                "AI", bundled=False, architecture="web" if tool.chat else "arm64",
                                details=details, tool=tool,
                                version=state.get("version", ""), size=state.get("size", 0))
    return result


def tool_version(app):
    if app.tool.web:
        return "Shortcut added" if app.tool.shortcut else ""
    version = f"Installed {app.version}" if app.version else ""
    if app.tool.latest and app.tool.latest != app.version:
        version += (" → " if app.version else "Available ") + app.tool.latest
    return version


@functools.lru_cache(maxsize=1)
def reaper_manager():
    # Never load a desktop helper into the guest-root package indexer.
    if os.geteuid() != 0 and REAPER_MANAGER.is_file():
        return runpy.run_path(str(REAPER_MANAGER))


def reaper_catalog():
    manager = reaper_manager()
    if not manager:
        return {}
    try:
        state = manager["status"]()
    except (OSError, ValueError):
        # Keep other apps usable. Install will report a damaged receipt.
        state = dict(installed_version="", latest_version="", auto_update=True)
    if os.getenv("LUMINUX_CATALOG_INSTALL") != "1" and not state["installed_version"]:
        return {}
    icon = str(manager["ICON"]) if state["installed_version"] and manager["ICON"].is_file() else "audio-x-generic"
    app = App(REAPER, "REAPER", "Record, edit and mix audio and MIDI · DAW", icon,
              "Audio & Video", bundled=False, architecture="arm64", version=state["installed_version"],
              reaper_latest=state["latest_version"], reaper_automatic=state["auto_update"],
              reapertino=state.get("reapertino", False),
              details="Record, edit and mix audio and MIDI. Luminux downloads REAPER for Linux ARM64 "
              "from Cockos at reaper.fm and ReaPertino Dark 13 from GitHub (about 32 MiB extra). "
              "It verifies both downloads with SHA-256. Allow 512 MiB free. New profiles start with "
              "the Dark 13 layout, panels and toolbars. REAPER is proprietary and requires a Cockos "
              "license after the 60-day evaluation. Updates keep your projects, preferences and license.")
    return {REAPER: app}


def catalog():
    entries = json.loads((STORE / "catalog.json").read_text(encoding="utf8"))
    apps = {app.id: app for app in repository()}
    # Locally installed ARM64 browser packages may have no APT candidate.
    # Expose Open in Installed and search without creating an install target.
    for key, name in BROWSERS.items():
        if key not in apps and key in installed_packages() and launcher_for(key):
            apps[key] = App(key, name, "Installed ARM64 web browser.", key, "Internet",
                            bundled=False, repo=True, architecture="arm64")
    if os.environ.get("LUMINUX_CATALOG_INSTALL") == "1" and "brave-browser" not in apps:
        apps["brave-browser"] = App("brave-browser", "Brave", "Browse with Brave Stable for Linux ARM64.",
                                    "brave-browser", "Internet", bundled=False, repo=True, architecture="arm64",
                                    details="Install from Brave’s signed stable repository. Keep 2 GiB free. "
                                    "Brave uses the Chromium sandbox. If the kernel blocks it, try Firefox ESR. "
                                    "Choose your browser in Settings → General → Default Apps.")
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
    if os.environ.get("LUMINUX_CATALOG_INSTALL") == "1" or REEF in installed_packages():
        apps[REEF] = App(REEF, "Reef", "Run compatible Apple silicon and Universal Mac apps.",
                         "applications-other", bundled=False, repo=True, architecture="arm64",
                         details="Open a trusted .app, ZIP or DMG from your Mac software developer. "
                         "Reef is closed source and downloads directly from Cutefish with WebKit and Toolkit. "
                         "It uses the session GPU when available. Intel-only apps and Apple services are unsupported.")
    if os.environ.get("LUMINUX_CATALOG_INSTALL") == "1" or HANGOVER in installed_packages():
        apps[HANGOVER] = App(HANGOVER, "Windows Apps", "Run Windows desktop apps and install .exe or .msi packages.",
                             "application-x-ms-dos-executable", bundled=False, repo=True, architecture="arm64",
                             version="12.0-rc3", size=335120144,
                             details="Install and manage Windows desktop software, or open a document with a Windows app. "
                             "Hangover runs ARM64 programs with Wine and translates x86 and x64 with FEX. "
                             "Wine Mono supports some .NET Framework apps. Compatibility varies. Only run "
                             "trusted programs, as they can change Linux files. Allow 3 GiB plus space for apps. "
                             "Luminux verifies both downloads from GitHub. Manage automatic Windows Apps updates in session settings.")
    apps.update(artcraft_catalog())
    apps.update(coding_catalog())
    apps.update(reaper_catalog())
    if DEB:
        for key in DEB["tracked"]():
            if key not in installed_versions() or key in RUNTIMES:
                continue
            arch, version = installed_versions()[key]
            current = apps.get(key)
            # Keep an unrelated bundled or offline launcher of the same name.
            ident = "deb:" + key if current and not current.repo else key
            current = apps.get(ident)
            app = current or App(key, key, "Installed from a local Debian package.", key,
                                 "Local packages", bundled=False, repo=True)
            apps[ident] = replace(app, architecture=arch, version=version, size=0, local_deb=True,
                                details="APT can update this package if an enabled repository offers a newer "
                                "version. Otherwise, open a newer .deb file to update it.")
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


def read_file(path, limit, *, allow_empty=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or not (0 if allow_empty else 1) <= info.st_size <= limit:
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
    if app.id == REAPER:
        if not app.installed:
            raise StoreError("Install REAPER first.")
        return "/usr/bin/python3", ["-I", str(REAPER_MANAGER), "open"]
    if app.tool:
        if not app.installed:
            raise StoreError(f"Install {app.name} from AI first.")
        return "/usr/bin/python3", [str(CODING_MANAGER), "open", app.tool.key]
    if app.id in RUNTIMES:
        if app.installed and app.can_open:
            return RUNTIMES[app.id], []
        raise StoreError(f"Install {app.name} from the Cutefish section first.")
    if app.repo:
        desktop = launcher_for(app.id) if app.installed else None
        if not desktop:
            raise StoreError("No desktop launcher is available for this package.")
        if app.artcraft:
            sync_artcraft()
        if app.id in BROWSERS:
            args = [] if app.id == "chromium" else ["--browser=" + app.id]
            launcher = BIN / ("luminux-chromium" if app.id == "chromium" else "luminux-browser")
            if __file__ == "/tmp/luminux-store":
                launcher = Path("/tmp/luminux-browser")
            if launcher.is_file():
                return str(launcher), args
            raise StoreError("Run Install Cutefish preview to update the browser launcher.")
        return "/usr/bin/gio", ["launch", desktop]
    if not app.bundled:
        verify(app)
    if app.id == "settings" and __file__ == "/tmp/luminux-store" and os.access("/tmp/cutefish-settings", os.X_OK):
        return "/tmp/cutefish-settings", ["-m", "appearance"]
    if app.id in ("filemanager", "system-monitor") and __file__ == "/tmp/luminux-store":
        client = "/tmp/cutefish-" + app.id
        if os.access(client, os.X_OK):
            return client, []
    return str(app.binary), ["-m", "appearance"] if app.id == "settings" else []


def perform(app, action):
    if action in ("apply-layout", "restore-layout") and (
            app.id != REAPER or not app.installed or os.geteuid() == 0 or os.getenv("LUMINUX_CATALOG_INSTALL") != "1"):
        raise StoreError("Manage the layout from REAPER’s installed details in the Luminux Cutefish session.")
    if action == "open":
        executable, args = launch_args(app)
        os.execv(executable, [executable, *args])
    if app.id == REAPER:
        result = subprocess.run(["/usr/bin/python3", "-I", str(REAPER_MANAGER), action],
                                capture_output=True, text=True, errors="replace", timeout=480)
        if result.returncode:
            raise StoreError(result.stderr.strip()[:240] or "REAPER operation failed.")
        if action in ("install", "remove", "update"):
            sync_menus()
        return
    if app.tool:
        raise StoreError("Manage AI apps in the App Store.")
    if app.repo:
        if action != "install":
            raise StoreError("Use APT to remove Debian packages.")
        return request_install(app)
    if app.bundled:
        raise StoreError("Bundled apps are managed by Cutefish setup.")
    if action == "install":
        install(app)
    elif action == "remove":
        remove(app)
    sync_menus()


def reef_office_choices(choices):
    # Protect the handoff from fuzzy search matches, development packages,
    # unrelated software and any future foreign-architecture catalogs.
    return [app for app in choices if app.repo and app.architecture == "arm64" and app.id in OFFICE]


def render_app_icon(icon, name, app_id, size):
    """Keep full-tile art full bleed and center bare symbols on a Cutefish tile."""
    from PyQt6.QtCore import Qt, QRectF
    from PyQt6.QtGui import QBrush, QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

    # Inspect a small thumbnail to distinguish a square tile from a circular
    # logo, account for transparent margins and give white glyphs contrast.
    source = icon.pixmap(size * 2, size * 2)
    artwork = None
    full = light = False
    if not source.isNull():
        thumb = source.toImage().scaled(20, 20, Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
        ink = {(x, y): color for y in range(20) for x in range(20)
               if (color := thumb.pixelColor(x, y)).alpha() >= 96}
        if ink:
            xs, ys = zip(*ink)
            left, top = min(xs), min(ys)
            width, height = max(xs) + 1 - left, max(ys) + 1 - top
            artwork = QRectF(left * source.width() / 20, top * source.height() / 20,
                             width * source.width() / 20, height * source.height() / 20)
            full = (0.93 <= artwork.width() / artwork.height() <= 1.07
                    and len(ink) >= width * height * .88)
            light = all(c.lightness() > 175 for c in ink.values())

    # Paint at double resolution so the clipped corners stay smooth even
    # with low-resolution Debian icons and at fractional display scales.
    ratio = QGuiApplication.instance().devicePixelRatio()
    pixels = round(size * ratio)
    result = QPixmap(pixels * 2, pixels * 2)
    result.fill(Qt.GlobalColor.transparent)
    p = QPainter(result)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.scale(result.width() / size, result.height() / size)
    bounds = QRectF(0, 0, size, size)
    mask = QPainterPath()
    mask.addRoundedRect(bounds, size * .235, size * .235)
    p.setClipPath(mask)
    background = QLinearGradient(0, 0, 0, size)
    if artwork is None:
        # A package without artwork gets its own stable monogram. Sidebar
        # category symbols must never stand in for an application's logo.
        hue = int(hashlib.sha256(app_id.encode()).hexdigest()[:4], 16) % 360
        # Keep the white lettering readable on yellows, greens and cyans.
        tone = 94 if 32 <= hue <= 188 else 124
        background.setColorAt(0, QColor.fromHsl(hue, 160, tone))
        background.setColorAt(1, QColor.fromHsl((hue + 16) % 360, 185, tone - 38))
    else:
        background.setColorAt(0, QColor("#535c70" if light else "#ffffff"))
        background.setColorAt(1, QColor("#242939" if light else "#e7ebf2"))
    p.fillRect(bounds, QBrush(background))
    if artwork is not None:
        target = QRectF(bounds)
        if not full:
            scale = size * .78 / max(artwork.width(), artwork.height())
            # Preserve antialiased edges just outside the sampled bounds.
            target = QRectF(size / 2 - artwork.center().x() * scale, size / 2 - artwork.center().y() * scale,
                            source.width() * scale, source.height() * scale)
            artwork = QRectF(source.rect())
        p.drawPixmap(target, source, artwork)
    else:
        words = re.findall(r"[a-zA-Z0-9]+", name) or [app_id or "?"]
        initials = "".join(word[0] for word in words[:2]).upper()
        font = p.font()
        font.setBold(True)
        font.setPixelSize(round(size * (.48 if len(initials) == 1 else .37)))
        p.setFont(font)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(bounds, Qt.AlignmentFlag.AlignCenter, initials)
    p.setPen(QPen(QColor(15, 27, 52, 38), 1.25))
    p.drawPath(mask)
    p.end()
    result = result.scaled(pixels, pixels, Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation)
    result.setDevicePixelRatio(ratio)
    return result


def svg(content, width=24, height=24, scale=2):
    from PyQt6.QtGui import QPixmap

    result = QPixmap()
    result.loadFromData((f'<svg xmlns="http://www.w3.org/2000/svg" width="{width*scale}" '
                         f'height="{height*scale}" viewBox="0 0 {width} {height}">{content}</svg>').encode())
    return result

def runtime_art():
    from PyQt6.QtGui import QIcon

    reef_icon = QIcon(svg("""
        <defs><linearGradient id="tide" x2="0" y2="1">
          <stop stop-color="#37d6d5"/><stop offset="1" stop-color="#1b6be9"/>
        </linearGradient></defs>
        <rect width="24" height="24" rx="6" fill="url(#tide)"/>
        <path d="M4 15Q7 12 10 15T16 15T22 15V18Q22 22 18 22H6Q2 22 2 18V16Z" fill="#1752b3" opacity=".42"/>
        <path d="M12 20V10M12 16Q6 16 6 10M12 13Q18 13 18 8M7 13L9 10M16 12L15 9M12 11Q9 10 9 6"
              stroke="white" stroke-width="1.9" stroke-linecap="round" fill="none"/>
        <circle cx="14" cy="5" r="1.35" fill="#fff"/>
    """, scale=11))
    windows_icon = QIcon(svg("""
        <defs><linearGradient id="dusk" x2=".4" y2="1">
          <stop stop-color="#6e99ff"/><stop offset="1" stop-color="#4743db"/>
        </linearGradient></defs>
        <rect width="24" height="24" rx="6" fill="url(#dusk)"/>
        <rect x="3" y="5" width="18" height="14" rx="2.5" fill="#fff"/>
        <path d="M3 8Q3 5 6 5H18Q21 5 21 8V9H3Z" fill="#dce8ff"/>
        <circle cx="5.75" cy="7" r=".8" fill="#536bf0"/>
        <circle cx="8.5" cy="7" r=".8" fill="#536bf0"/>
        <path d="M10 11L15.5 14L10 17Z" fill="#4743db" stroke="#4743db" stroke-linejoin="round"/>
    """, scale=11))
    return {REEF: reef_icon, HANGOVER: windows_icon}


def application_art(key):
    """Use the same exact app SVG as the shell even without Qt's platform theme."""
    from PyQt6.QtGui import QIcon

    if not re.fullmatch(r"[a-zA-Z0-9_.+-]{1,160}", key):
        return QIcon()
    theme = BUNDLE / "usr/share/icons/Cutefish/apps/scalable" / (key + ".svg")
    if theme.is_file():
        return QIcon(str(theme))
    return QIcon.fromTheme(key) if QIcon.hasThemeIcon(key) else QIcon()


def app_icon(app, size, *, runtime_icons=None):
    from PyQt6.QtGui import QIcon

    icon = (runtime_icons or {}).get(app.id)
    if icon is None:
        path = str(app.icon_path)
        if app.tool or app.artcraft or (app.id == "brave-browser" and path == str(BRAVE_ICON)):
            icon = QIcon(path)
        else:
            # Prefer exact Cutefish theme matches. A dashed package name
            # must not accidentally select a generic prefix icon.
            key = app.icon if app.bundled or (app.id == REAPER and not path.startswith("/")) else app.id
            icon = application_art(key)
            if icon.isNull() and path.startswith("/"):
                icon = QIcon(path)
            if icon.isNull() and app.repo and (launcher := launcher_for(app.id)):
                desktop = configparser.RawConfigParser(delimiters=("=",), strict=False)
                try:
                    desktop.read(launcher, encoding="utf-8")
                    key = desktop.get("Desktop Entry", "Icon", fallback="")
                    icon = application_art(key)
                except (OSError, UnicodeError, configparser.Error):
                    pass
            if icon.isNull() and app.id in {"brave-browser-beta", "brave-browser-nightly"}:
                icon = QIcon(str(BRAVE_ICON))
    return render_app_icon(icon, app.name, app.id, size)


def shell_launcher(app):
    """Use the actual desktop ID. Never take over a personal launcher."""
    if app.tool:
        manager = coding_manager()
        entry = manager.launcher(app.tool.key)
        return entry if read_file(entry, 4096) == manager.launcher_text(app.tool.key).encode() else None
    if app.id in RUNTIMES:
        name = REEF if app.id == REEF else "luminux-windows"
        entry = APPS / (name + ".desktop")
        target = Path(RUNTIMES[app.id] + ".desktop")
        return entry if entry.is_file() and entry.is_symlink() and entry.readlink() == target else None
    if app.repo:
        launcher = launcher_for(app.id)
        if launcher and not os.path.lexists(APPS / Path(launcher).name):
            return Path(launcher)
        return None
    return app.launcher if read_file(app.launcher, 4096) == app.entry() else None


def sync_icons(cache=Path("/tmp/luminux-icons")):
    """Render installed apps off the compositor thread in the desktop account."""
    import fcntl
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtGui import QGuiApplication, QIcon

    directory(cache, create=True)
    web = cache.with_name("luminux-web")
    directory(web, create=True)

    def write_tile(path, data):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            out.write(data)
        os.replace(out.name, path)

    # The registry and dpkg can finish at different times. Serialize snapshots
    # before reading the catalog so an old pass can't undo a later install.
    lock = os.open(cache, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        os.environ.update(QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="1")
        qt = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
        QIcon.setThemeName("Cutefish")
        runtime_icons = runtime_art()
        sync_artcraft()
        # Cutefish coalesces registry and dpkg status changes into this worker.
        # This catches external APT actions and installs after the Store closes.
        sync_menus()
        apps = catalog()
        for app in installed_desktop_apps():
            apps.setdefault(app.id, app)
        keep = set()
        for app in apps.values():
            # Built-ins already use these same Cutefish SVGs natively.
            # Preserve the shell's SVG masks and live clock/calendar.
            transient = app.tool and (app.tool.chat or app.tool.key == "t3")
            if app.bundled or not (transient or app.installed):
                continue
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not app_icon(app, 128, runtime_icons=runtime_icons).save(buffer, "PNG"):
                continue
            data = bytes(buffer.data())
            if transient:
                # An app opened directly from the Store has its own running
                # tile even when the user has not added a launcher for it.
                fallback = web / (app.tool.key + ".png")
                try:
                    same = read_file(fallback, 256 * 1024) == data
                except (OSError, StoreError):
                    same = False
                if not same:
                    write_tile(fallback, data)
                if not app.installed:
                    continue
            try:
                entry = shell_launcher(app)
            except (OSError, StoreError):
                continue  # Missing, user-edited or concurrently removed.
            if not entry or not re.fullmatch(r"[a-zA-Z0-9_.+-]{1,186}", entry.stem):
                continue
            # The shell caches bitmaps by path. Publish complete files only,
            # and avoid touching the watched directory when nothing changed.
            path = cache / f"{hashlib.sha256(data).hexdigest()}-{entry.stem}.png"
            keep.add(path)
            if not path.is_symlink() and path.is_file():
                continue
            write_tile(path, data)
        for path in cache.glob("*.png"):
            if path not in keep and re.fullmatch(r"[0-9a-f]{64}-[a-zA-Z0-9_.+-]{1,186}\.png", path.name):
                path.unlink(missing_ok=True)
    finally:
        os.close(lock)


def window(apps, updates=False, query=None, reef_office=False, compatibility=False, firefox=False, deb=None):
    from PyQt6.QtCore import Qt, QSettings, QThread, QProcess, QTimer, QSize, QRectF
    from PyQt6.QtGui import QIcon, QKeySequence, QShortcut, QPainter, QPainterPath, QColor
    from PyQt6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout,
                                 QCheckBox, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                                 QFileDialog, QVBoxLayout, QWidget)

    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("App Store")
    qt.setDesktopFileName("luminux-store")
    QIcon.setThemeName("Cutefish")
    qt.setWindowIcon(QIcon(str(STORE / "luminux-store.svg")))

    # Small, purpose-drawn sidebar symbols mirror the panels in Cutefish Settings.
    sections = {
        "Discover": ("#167aff", "M10 4Q11 12 18 12Q11 13 10 20Q9 13 3 12Q9 11 10 4Z M18 3V9M15 6H21"),
        "Installed": ("#18b776", "M5 5H19V19H5Z M8 12L11 15L16 9"),
        "Offline": ("#ee932b", "M12 4V15M7 10L12 15L17 10M5 15V19H19V15"),
        "Cutefish": ("#07b8d6", "M4 6Q15 18 21 12Q15 5 4 18M16 12H16.2"),
        "Updates": ("#356bf7", "M20 10A8 8 0 0 0 6 7L4 10M4 5V10H9M4 14A8 8 0 0 0 18 17L20 14M20 19V14H15"),
        "AI": ("#8258df", "M12 4H7Q4 4 4 7V15Q4 18 7 18H8V21L12 18H17Q20 18 20 15V12M16 3Q16 7 21 7Q16 7 16 11Q16 7 12 7Q16 7 16 3ZM8 13H14"),
        "ArtCraft": ("#e76348", "M6 14L16 4Q18 2 20 4Q22 6 20 8L10 18ZM14 6L18 10M6 14L4 20L10 18"),
        "Internet": ("#1786ff", "M3.5 12a8.5 8.5 0 1 0 17 0a8.5 8.5 0 1 0 -17 0M4 12H20M12 4Q5 12 12 20Q19 12 12 4"),
        "Productivity": ("#ff9138", "M4 8H20V19H4ZM9 8V5H15V8M4 12H20M12 12V14"),
        "Graphics": ("#cc5cf4", "M4 5H20V19H4ZM5 17L10 11L16 18M13 14L16 11L20 16M15 8H15.5"),
        "Audio & Video": ("#ff557a", "M9 17V7L19 5V15M9 17a2.6 2.2 0 1 0 -5.2 0a2.6 2.2 0 1 0 5.2 0M19 15a2.6 2.2 0 1 0 -5.2 0a2.6 2.2 0 1 0 5.2 0"),
        "Development": ("#59617b", "M8 8L4 12L8 16M16 8L20 12L16 16M14 5L10 19"),
        "Education": ("#7164ed", "M12 7Q8 4 4 6V18Q8 16 12 19Q16 16 20 18V6Q16 4 12 7V19"),
        "Games": ("#16bca1", "M8 7H16Q20 7 21 16Q21 21 16 16H8Q3 21 3 16Q4 7 8 7M7 11.5H11M9 9.5V13.5M15 12H15.2M17 10H17.2"),
        "Utilities": ("#8691a2", "M4 8H9M15 8H20M4 16H12M18 16H20M9 8a3 3 0 1 0 6 0a3 3 0 1 0 -6 0M12 16a3 3 0 1 0 6 0a3 3 0 1 0 -6 0"),
    }

    def tile(color, path):
        return QIcon(svg(f'<rect width="24" height="24" rx="6" fill="{color}"/>'
                         f'<path fill="none" stroke="white" stroke-width="1.7" stroke-linecap="round" '
                         f'stroke-linejoin="round" d="{path}"/>'))

    tiles = {name: tile(*value) for name, value in sections.items()}
    magnifier = QIcon(svg('<g stroke="#848b96" stroke-width="2" fill="none">'
                          '<circle cx="10" cy="10" r="6"/><path d="M14 14L20 20"/></g>'))

    def label(text, style="", elide=False):
        widget = (ShortLabel if elide else QLabel)()
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setText(text)
        widget.setObjectName(style)
        if elide:
            widget.original = text
            widget.setToolTip(text)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        return widget

    class ShortLabel(QLabel):
        def resizeEvent(self, event):
            super().resizeEvent(event)
            self.setText(self.fontMetrics().elidedText(self.original, Qt.TextElideMode.ElideRight, self.width()))

    def layout(parent, direction=QVBoxLayout, margin=(0, 0, 0, 0), spacing=0):
        box = direction(parent)
        box.setContentsMargins(*margin)
        box.setSpacing(spacing)
        return box

    def frame(name):
        widget = QFrame()
        widget.setObjectName(name)
        return widget

    runtime_icons = runtime_art()

    class AppIcon(QLabel):
        # Discover can contain over 100 apps. Resolve the theme and render
        # only the rows that actually scroll into view, once per widget.
        def __init__(self, app, size):
            super().__init__()
            self.pending = app
            self.setFixedSize(size, size)
            self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def paintEvent(self, event):
            if self.pending is not None:
                self.setPixmap(app_icon(self.pending, self.width(), runtime_icons=runtime_icons))
                self.pending = None
            super().paintEvent(event)

    # Original vector art. The tablet pen stays at its natural proportions as
    # the window is resized. No remote promotional assets or network activity.
    art = svg("""
        <defs>
          <linearGradient id="sky" x1="0" y1="1" x2="1" y2="0">
            <stop stop-color="#4943c7"/><stop offset=".56" stop-color="#8575fa"/><stop offset="1" stop-color="#58d3f4"/>
          </linearGradient>
          <linearGradient id="ink">
            <stop stop-color="#6756dd"/><stop offset=".32" stop-color="#f775c2"/>
            <stop offset=".64" stop-color="#ff956f"/><stop offset="1" stop-color="#ffdf75"/>
          </linearGradient>
          <linearGradient id="pen" x1="0" y1="0" x2="0" y2="1">
            <stop stop-color="#fff"/><stop offset=".5" stop-color="#eff6ff"/><stop offset="1" stop-color="#abb6ec"/>
          </linearGradient>
        </defs>
        <rect width="850" height="148" fill="url(#sky)"/>
        <path fill="#4650cf" d="M200 160Q410 78 611 137T870 25V148Z"/>
        <path fill="#56c5ff" d="M425 160C503 87 488 5 628 48S790 149 862 19V170Z"/>
        <path fill="#c1faf8" d="M409 151C513 77 456 27 577 29C457 2 492 87 409 151"/>
        <path fill="#9963f8" d="M270 175C514 140 442 42 613 82S766 89 862 30V170Z"/>
        <path fill="url(#ink)" d="M298 153C513 100 476 15 599 56S710 117 760 84C742 130 666 129 606 109S438 172 298 153Z"/>
        <path fill="#ffbd95" d="M443 154C554 66 600 101 659 126C512 87 497 170 443 154"/>
        <path fill="#ebedff" d="M599 83Q644 101 670 96Q650 106 599 83M469 22l2 8 7 2-7 2-2 8-2-8-7-2 7-2Z
          M691 23l2 11 9 2-9 2-2 11-2-11-9-2 9-2ZM794 71l2 9 7 2-7 2-2 9-2-9-7-2 7-2Z"/>
        <g transform="translate(663 107) rotate(-30)">
          <rect x="24" y="-8" width="191" height="20" rx="10" fill="#2b2564" opacity=".2"/>
          <path fill="url(#pen)" d="M4 0L35-11H203a11 11 0 0 1 0 22H35Z"/>
          <path d="M0 0L18-5V5Z" fill="#312e52"/>
          <path fill="#594bc4" d="M181-11h5v22h-5Z"/>
          <rect x="45" y="-3" width="32" height="5" rx="2" fill="#9da9dd"/>
        </g>""", 850, 148)

    class Feature(QPushButton):
        def paintEvent(self, event):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()), 15, 15)
            p.setClipPath(path)
            p.fillRect(self.rect(), QColor("#4943c7"))
            if not art.isNull():
                width = max(500, min(self.width(), 850))
                p.drawPixmap(self.width() - width, 0, width, self.height(), art)
            if self.hasFocus() or self.underMouse():
                p.fillRect(self.rect(), QColor(0, 0, 55, 30))
            p.end()

    class Transaction(QThread):
        def __init__(self, app, action):
            super().__init__()
            self.app, self.action, self.error = app, action, ""

        def run(self):
            try:
                if self.action == "open":
                    executable, args = launch_args(self.app)
                    if executable == "/usr/bin/gio":
                        # gio returns after dispatch. Starting gio alone says
                        # nothing about whether the desktop entry succeeded.
                        result = subprocess.run([executable, *args], timeout=15,
                                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL, start_new_session=True)
                        started = result.returncode == 0
                    else:
                        started, _ = QProcess.startDetached(executable, args)
                    if not started:
                        raise StoreError(f"Could not open {self.app.name}.")
                else:
                    perform(self.app, self.action)
            except (OSError, StoreError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
                self.error = str(error) if isinstance(error, StoreError) else "App operation failed."

    allow_install = os.environ.get("LUMINUX_CATALOG_INSTALL") == "1"
    tools = coding_manager()
    initial = "Updates" if updates and allow_install else "Discover"
    if firefox:
        query = "firefox-esr"
    if compatibility and tools and os.getenv("LUMINUX_KVM") == "1":
        initial = "AI"
    with package_db() as db:
        index_ready = db is not None

    class ReviewDeb(QThread):
        def __init__(self, path):
            super().__init__()
            self.path, self.error = path, ""

        def run(self):
            try:
                self.review, self.staged = DEB["prepare"](self.path)
            except ValueError as error:
                self.error = str(error)
            except (OSError, subprocess.SubprocessError):
                self.error = "Couldn’t read this package. Check the file and free space, then try again."

    class Scan(QThread):
        def __init__(self, revision):
            super().__init__()
            self.revision, self.result = revision, None

        def run(self):
            try:
                self.result = update_plan()
            except (OSError, StoreError, ValueError, subprocess.SubprocessError):
                pass

    class MenuDetails(QFrame):
        """Read and change per-app policy through the same CLI as Settings."""
        def __init__(self, desktop, parent):
            super().__init__(parent)
            self.desktop = desktop
            self.setObjectName("group")
            box = layout(self, margin=(12, 10, 12, 10), spacing=5)
            self.summary = label("Checking compatibility…", "sub")
            self.summary.setWordWrap(True)
            self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.toggle = QCheckBox("Allow integration")
            self.toggle.setToolTip("Close and reopen this app to apply your choice.")
            self.toggle.clicked.connect(lambda on: self.run("enable" if on else "disable"))
            manage = QPushButton("App Integration…")
            manage.clicked.connect(self.settings)
            row = QHBoxLayout()
            row.addWidget(self.toggle)
            row.addStretch()
            row.addWidget(manage)
            box.addWidget(label("Global menus", "name"))
            box.addWidget(self.summary)
            box.addLayout(row)
            self.run("list")

        def settings(self):
            if not QProcess.startDetached("/tmp/cutefish-settings", ["-m", "integration"])[0]:
                self.summary.setText("Could not open Settings. Restart the desktop and try again.")
            else:
                self.window().accept()

        def run(self, action):
            self.toggle.setEnabled(False)
            self.action = action
            args = ["-I", str(MENU_HELPER), action]
            if action != "list":
                self.summary.setText("Applying menu settings…")
                args.append(self.desktop)
            # A user can dismiss Details while a preference write is in
            # progress. Let the process finish without keeping the dialog alive.
            worker = self.worker = QProcess(qt)
            worker.setStandardErrorFile(QProcess.nullDevice())
            worker.finished.connect(self.done)
            worker.finished.connect(worker.deleteLater)
            worker.errorOccurred.connect(self.error)
            timeout = QTimer(worker)
            timeout.setSingleShot(True)
            timeout.timeout.connect(worker.kill)
            timeout.start(45000)
            worker.start("/usr/bin/python3", args)

        def error(self, error):
            if error == QProcess.ProcessError.FailedToStart:
                self.worker.deleteLater()
                self.failed()

        def failed(self):
            self.toggle.hide()
            self.summary.setText("Could not read or save menu settings. Reapply in App Integration.")

        def done(self, code, status):
            if code or status != QProcess.ExitStatus.NormalExit:
                return self.failed()
            if self.action != "list":
                return self.run("list")
            try:
                summary, allowed = menu_details(bytes(self.worker.readAllStandardOutput()), self.desktop)
            except (TypeError, ValueError, KeyError, RecursionError):
                return self.failed()
            self.summary.setText(summary)
            self.toggle.setVisible(allowed is not None)
            self.toggle.setChecked(bool(allowed))
            self.toggle.setEnabled(allowed is not None)
            if (allowed and self.desktop.startswith("ai.storyteller.")
                    and ("Downloading the Luminux editor" in summary or "Preparing the matching" in summary)):
                QTimer.singleShot(3000, self.refresh_transfer)

        def refresh_transfer(self):
            if self.isVisible() and self.toggle.isEnabled():
                self.run("list")

    class Store(QWidget):
        def __init__(self):
            super().__init__()
            self.job = None
            self.tool_job = None
            self.pending_tool = None
            self.state = package_status() if allow_install else None
            self.editor_transfer = None
            self.awaiting = None
            self.handoff = None
            self.scan = None
            self.revision = 0
            self.plan = None
            self.scan_failed = False
            self.setObjectName("store")
            self.setWindowTitle("App Store")
            self.resize(984, 556)
            self.setMinimumSize(644, 404)
            root = layout(self, QHBoxLayout)
            side = frame("side")
            side.setFixedWidth(192)
            root.addWidget(side)
            rail = layout(side, margin=(11, 13, 11, 10))
            self.search = QLineEdit()
            self.search.setAccessibleName("Search apps and Debian ARM64 packages")
            self.search.setPlaceholderText("Apps or packages")
            self.search.setToolTip("Search ARM64 apps and Debian command-line packages")
            self.search.setClearButtonEnabled(True)
            self.search.addAction(magnifier, QLineEdit.ActionPosition.LeadingPosition)
            self.search.setFixedHeight(30)
            rail.addWidget(self.search)
            rail.addSpacing(12)
            self.group = QButtonGroup(self)
            self.group.setExclusive(True)
            links = QWidget()
            nav = layout(links)
            for name, icon in tiles.items():
                if name == "Updates" and not allow_install:
                    continue
                if name == "AI" and not tools:
                    continue
                if name == "ArtCraft" and not any(a.artcraft for a in apps.values()):
                    continue
                if name == "Internet":
                    nav.addSpacing(14)
                    nav.addWidget(label("Categories", "caption"))
                    nav.addSpacing(6)
                button = QPushButton(icon, " " + name.replace("&", "&&"))
                button.setAccessibleName(name)
                button.setObjectName("nav")
                button.setIconSize(QSize(24, 24))
                button.setCheckable(True)
                button.setChecked(name == initial)
                button.setFixedHeight(35)
                button.clicked.connect(lambda checked, title=name: self.select(title))
                self.group.addButton(button)
                nav.addWidget(button)
            nav.addStretch()
            self.scroller(rail).setWidget(links)
            if allow_install and DEB:
                open_deb = QPushButton("Open .deb…")
                open_deb.setAccessibleName("Open a local Debian package")
                open_deb.setObjectName("action")
                open_deb.setFixedHeight(32)
                open_deb.clicked.connect(lambda: self.open_deb())
                rail.addWidget(open_deb)

            right = QWidget()
            root.addWidget(right, 1)
            body = layout(right)
            header = QWidget()
            header.setFixedHeight(56)
            top = layout(header, QHBoxLayout, (22, 0, 22, 0))
            self.heading = label(initial, "heading")
            top.addWidget(self.heading)
            top.addStretch()
            self.count = label("", "sub")
            top.addWidget(self.count)
            body.addWidget(header)
            self.scroll = self.scroller(body)
            self.transfer = QWidget()
            transfer = layout(self.transfer, QHBoxLayout, (22, 8, 22, 8), 10)
            self.transfer_text = label("")
            self.transfer_text.setWordWrap(True)
            transfer.addWidget(self.transfer_text, 1)
            self.meter = QProgressBar()
            self.meter.setAccessibleName("Download progress")
            self.meter.setTextVisible(False)
            self.meter.setFixedSize(95, 8)
            transfer.addWidget(self.meter)
            self.cancel = QPushButton("Cancel")
            self.cancel.clicked.connect(self.cancel_transfer)
            transfer.addWidget(self.cancel)
            body.addWidget(self.transfer)
            self.transfer.hide()
            self.status = label("", "status", True)
            self.status.setFixedHeight(35)
            body.addWidget(self.status)

            self.debounce = QTimer(self)
            self.debounce.setSingleShot(True)
            self.debounce.timeout.connect(self.refresh)
            self.search.textChanged.connect(lambda: self.debounce.start(200))
            self.search.returnPressed.connect(self.refresh)
            QShortcut(QKeySequence.StandardKey.Find, self, activated=self.search.setFocus)
            QShortcut(QKeySequence.StandardKey.Refresh, self, activated=self.refresh)
            QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self.search.clear)
            self.expire = QTimer(self)
            self.expire.setSingleShot(True)
            self.expire.timeout.connect(self.hint)
            self.current = initial
            self.reef_office = reef_office
            if reef_office:
                self.search.setText("LibreOffice")
                self.search.textChanged.connect(self.end_reef_search)
            elif query:
                self.search.setText(query)
            self.refresh()
            if tools:
                # A daily check or another Store can publish a new version.
                self.tool_poll = QTimer(self)
                self.tool_poll.timeout.connect(self.refresh_tools)
                self.tool_poll.start(2500)
            if allow_install:
                self.poll = QTimer(self)
                self.poll.timeout.connect(self.check_status)
                self.poll.start(500)
                if self.state and self.state.phase in RESULT_PHASES:
                    self.hint(operation_message(self.state))
                    self.expire.start(9000)

        @staticmethod
        def scroller(parent):
            area = QScrollArea()
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            parent.addWidget(area, 1)
            return area

        def end_reef_search(self):
            self.reef_office = False

        def select(self, title):
            self.current = title
            self.search.clear()
            self.refresh()

        def working(self):
            return bool(self.awaiting or (self.state and self.state.phase in ACTIVE_PHASES))

        def on_updates(self):
            return self.current == "Updates" and not self.search.text().strip()

        def redraw(self):
            position = self.scroll.verticalScrollBar().value()
            self.refresh()
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(position))

        def editor_status(self):
            # Only watch the just-installed editor. Keep Open available for
            # anyone who needs the original application during a transfer.
            key, started, last = self.editor_transfer
            progress = Path.home() / ".local/share/luminux/artcraft" / key / "progress.json"
            if time.time() > started + 1900:
                self.editor_transfer = None
                return
            try:
                if not progress.is_file() or progress.is_symlink() or progress.stat().st_size > 2048:
                    raise ValueError()
                state = json.loads(progress.read_bytes())
                if state["time"] < started - 3 or not isinstance(state["message"], str):
                    raise ValueError()
            except (OSError, TypeError, ValueError, KeyError):
                if time.time() > started + 15:
                    self.editor_transfer = None
                return
            message = state["message"][:180]
            if state.get("loading") is True:
                if message != last:
                    self.editor_transfer = key, started, message
                    self.hint(ARTCRAFT[key].name + " · " + message + " Open now uses publisher menus.")
                    self.expire.start(15000)
            else:
                self.editor_transfer = None
                self.hint(ARTCRAFT[key].name + " · " + message)
                self.expire.start(10000)

        def check_status(self):
            new = package_status()
            if self.editor_transfer and not self.working() and not self.job:
                self.editor_status()
            if self.pending_tool and time.monotonic() > self.tool_deadline:
                self.pending_tool = None
                self.redraw()
                self.hint("Package setup timed out. Retry the AI app installation when setup finishes.")
                self.expire.start(9000)
            if not new or (self.state and new.seq <= self.state.seq):
                if self.awaiting and time.monotonic() > self.awaiting:
                    self.discard_deb()
                    self.awaiting = None
                    self.pending_tool = None
                    self.redraw()
                    self.hint("The package service did not respond. Retry while Cutefish is active.")
                    self.expire.start(9000)
                return
            old, self.state = self.state, new
            self.editor_transfer = None
            if new.phase == "done" and new.action.startswith(ARTCRAFT_INSTALL):
                editor = new.action.removeprefix(ARTCRAFT_INSTALL)
                if editor in ARTCRAFT:
                    self.editor_transfer = editor, time.time(), None
            if self.handoff and (new.action != self.handoff[0] or new.phase in RESULT_PHASES):
                self.discard_deb()
            self.awaiting = None
            # This signal belongs to the Android APT worker. A different
            # request, cancellation, error or timeout must never start an app
            # download, even if a later operation installs the same packages.
            resume = None
            if self.pending_tool and (new.action != CODING_DEPS or new.phase not in ACTIVE_PHASES):
                if new.action == CODING_DEPS and new.phase == "done":
                    resume = self.pending_tool
                self.pending_tool = None
            # The chooser shows individual percentages. Avoid rebuilding
            # the Updates page for every step of the same download.
            if (old and old.action == new.action == "darling" and old.phase == new.phase == "refresh"
                    and old.automatic == new.automatic):
                return
            message = operation_message(new)
            if old and old.action == new.action and old.phase in ARTCRAFT_DOWNLOADS and new.phase in ARTCRAFT_DOWNLOADS:
                self.hint(message)
                return
            if new.action != "darling" and new.phase in RESULT_PHASES - {"busy", "cancelled"}:
                # A failed operation can still have refreshed indexes or
                # installed some packages. Read dpkg again in either case.
                self.revision += 1
                self.plan, self.scan_failed = None, False
                installed_packages.cache_clear()
                installed_versions.cache_clear()
                installed_desktop_apps.cache_clear()
                try:
                    sync_artcraft()
                    if menu_session():
                        QProcess.startDetached("/usr/bin/python3", ["-I", str(MENU_HELPER), "sync"])
                    fresh = catalog()
                    apps.clear()
                    apps.update(fresh)
                except (StoreError, OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
                    if new.phase not in BRAVE_ERRORS:
                        message = "Could not reload the App Store catalog. Check for updates again."
            if self.on_updates() or new.phase in RESULT_PHASES or not old or old.phase not in ACTIVE_PHASES:
                self.redraw()
            self.hint(message)
            if new.phase in RESULT_PHASES:
                self.expire.start(10000)
            if resume:
                if tools.needs_dependencies():
                    self.hint("Some coding packages are still missing. Check Debian packages and retry.")
                else:
                    self.run_tool("install", resume)

        def discard_deb(self):
            if self.handoff:
                with contextlib.suppress(OSError):
                    self.handoff[1].unlink(missing_ok=True)
                self.handoff = None

        def open_deb(self, path=None):
            if not allow_install or not DEB:
                QMessageBox.warning(self, "App Store", "Use a Luminux Debian 13 installation and enable "
                                    "“Trust this Cutefish desktop” to install Debian packages.")
                return
            if self.working() or self.job:
                self.hint("Finish the current request first.")
                return
            if path is None:
                path, _ = QFileDialog.getOpenFileName(self, "Open Debian package", str(Path.home()),
                                                       "Debian packages (*.deb *.DEB)")
                if not path:
                    return
            self.hint("Reading the local package…")
            self.job = ReviewDeb(Path(path))
            self.job.finished.connect(self.review_deb)
            self.job.start()

        def review_deb(self):
            job, self.job = self.job, None
            job.deleteLater()
            self.hint()
            if job.error:
                QMessageBox.warning(self, "Debian package", job.error)
                return
            item = job.review
            try:
                verb = "Update" if item.previous else "Install"
                version = f"{item.previous} → {item.version}" if item.previous else item.version
                box = QMessageBox(self)
                box.setWindowTitle("Local Debian package")
                box.setTextFormat(Qt.TextFormat.PlainText)
                box.setText(f"{verb} {item.package}?\n{version}   ·   {item.architecture.upper()}   ·   "
                            f"{item.size / 1048576:.2f} MiB")
                box.setInformativeText("Publisher unverified. Install only if you trust the source. "
                                       "Package scripts can change this Linux installation, its repositories "
                                       "and your files. APT may download dependencies.")
                box.setDetailedText("SHA-256\n" + item.digest)
                box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
                confirm = box.button(QMessageBox.StandardButton.Yes)
                confirm.setText(verb)
                box.setDefaultButton(QMessageBox.StandardButton.Cancel)
                box.exec()
                accepted = box.clickedButton() == confirm
                box.deleteLater()
                if not accepted:
                    return
                if self.job or self.working():
                    self.hint("Another request started. Reopen the file when it finishes.")
                    return
                op = DEB_INSTALL + item.digest
                self.handoff = op, DEB["publish"](job.staged, item.digest)
                if not self.manage(op):
                    self.discard_deb()
                else:
                    next(b for b in self.group.buttons() if b.accessibleName() == "Installed").click()
            except (OSError, ValueError):
                self.hint("Couldn’t send the package. Check free space and reopen it.")
            finally:
                with contextlib.suppress(OSError):
                    job.staged.unlink(missing_ok=True)

        def manage(self, operation):
            if self.working() or self.job:
                self.hint("Finish the current request first.")
                return
            choices = {
                "update": ("Update all packages?", "Upgrade installed Debian packages and managed tools. Reopen updated apps to use the new versions."),
                "auto-on": ("Enable automatic updates?", "Update Debian packages now and daily while Cutefish is open. Downloads can use mobile data."),
                "auto-off": ("Turn off automatic updates?", "You can still update Debian packages manually. This leaves other app schedules unchanged."),
            }
            if operation in choices and not self.approve_package(*choices[operation]):
                return
            try:
                send_request(operation)
            except (StoreError, OSError):
                self.hint("Couldn’t contact the package service. Try again.")
                return
            self.awaiting = time.monotonic() + 12
            # Do not destroy the emitting button inside its click handler.
            QTimer.singleShot(0, self.redraw)
            return True

        def scanned(self):
            scan, self.scan = self.scan, None
            if scan.revision == self.revision:
                self.plan = scan.result
                self.scan_failed = self.plan is None
            scan.deleteLater()
            if self.on_updates():
                self.redraw()

        def tools_busy(self):
            return bool(self.tool_job or self.pending_tool)

        def refresh_tools(self):
            if self.tool_job:
                return
            fresh = coding_catalog()
            if any(apps.get(key) != value for key, value in fresh.items()):
                apps.update(fresh)
                if self.search.text() or self.current in {"Installed", "AI", "Updates"}:
                    self.redraw()

        def browser_picker(self):
            started, _ = QProcess.startDetached("/tmp/luminux-browser", ["--choose"])
            if not started:
                self.hint("Restart Cutefish to refresh the browser launcher.")

        def kvm_browser(self):
            import kvm_session
            import kvm_workspace
            installed = kvm_session.installed()
            outdated = not installed and (kvm_session.ROOT / "root.sqfs").is_file()
            dialog = QDialog(self)
            dialog.setWindowTitle("App compatibility")
            dialog.setFixedWidth(450)
            box = QVBoxLayout(dialog)
            box.setContentsMargins(24, 20, 24, 20)
            box.setSpacing(12)
            box.addWidget(label("Open apps in Cutefish", "groupHeading", True))
            if installed:
                setup = "Ready. Choose Open with compatibility in the app’s details. Rebuild to update Debian."
            elif outdated:
                setup = "Rebuild to update the installed image. Keep 5 GiB free. Home and the workspace disk are preserved."
            else:
                setup = "Allow 5 GiB of internal space for setup. This requires a rooted chroot with KVM support."
            for text in (
                setup,
                "Use this option for desktop packages that require additional Linux features. "
                "CPU and memory adjust automatically. Firefox web apps run directly in Cutefish.",
                "Apps share /home/luminux, including private keys and credentials. Only open apps "
                "you trust. Windows may use the clipboard. Browser data outside Home is temporary."):
                detail = label(text, "sub")
                detail.setWordWrap(True)
                box.addWidget(detail)
            advanced = QPushButton("Advanced Linux workspace…")
            advanced.setAccessibleName("Linux workspace, disk backups and x86 apps")
            advanced.clicked.connect(lambda: dialog.done(3))
            box.addWidget(advanced)
            actions = QHBoxLayout()
            box.addLayout(actions)
            cancel = QPushButton("Close")
            cancel.clicked.connect(dialog.reject)
            actions.addWidget(cancel)
            actions.addStretch()
            update = QPushButton("Rebuild" if installed or outdated else "Install")
            update.setObjectName("action")
            update.setEnabled(not self.working() and not self.tools_busy())
            update.clicked.connect(lambda: dialog.done(2))
            actions.addWidget(update)
            if installed:
                launch = QPushButton("Open Chromium")
                launch.setObjectName("action")
                launch.clicked.connect(dialog.accept)
                actions.addWidget(launch)
                launch.setDefault(True)
            choice = dialog.exec()
            if choice == 2:
                self.manage(KVM_INSTALL)
            elif choice == 3:
                ready = installed and (kvm_session.ROOT / "system-v1").is_file()
                kvm_workspace.ui(self, ready, kvm_session.launch)
            elif choice == 1 and installed:
                if not kvm_session.launch(""):
                    self.hint("Couldn’t open Chromium. Restart Cutefish and retry.")

        def tool_summary(self, rows):
            header = QHBoxLayout()
            if self.on_updates():
                rows.addWidget(label("AI apps", "groupHeading"))
            if os.getenv("LUMINUX_KVM") == "1" and Path("/tmp/kvm_session.py").is_file():
                vm = QPushButton("App compatibility…")
                vm.setObjectName("action")
                vm.setFixedHeight(30)
                vm.clicked.connect(self.kvm_browser)
                header.addWidget(vm)
            choose = QPushButton("Browser…")
            choose.setAccessibleName("Default browser")
            choose.setToolTip("Default browser for links and external sign-ins")
            choose.setObjectName("action")
            choose.setFixedHeight(30)
            choose.clicked.connect(self.browser_picker)
            header.addWidget(choose)
            check = QPushButton("Check AI apps")
            check.setObjectName("action")
            check.setFixedHeight(30)
            check.setEnabled(not self.tools_busy())
            check.clicked.connect(lambda: self.run_tool("check"))
            header.addWidget(check)
            header.addStretch()
            rows.addLayout(header)
            rows.addSpacing(6)
            caption = label("Web apps and T3 Code open in their own Firefox windows. "
                            "Select an app’s name for more options.", "sub")
            caption.setWordWrap(True)
            rows.addWidget(caption)
            browser = apps.get("firefox-esr")
            if not self.on_updates() and allow_install and browser and browser.repo and not browser.installed:
                install = QPushButton("Install Firefox ESR")
                install.setAccessibleName("Install Firefox ESR")
                install.setObjectName("action")
                install.setFixedHeight(30)
                install.setEnabled(not self.working() and not self.tools_busy())
                install.clicked.connect(lambda: self.request(browser, "install"))
                rows.addSpacing(6)
                rows.addWidget(install, alignment=Qt.AlignmentFlag.AlignLeft)
            rows.addSpacing(10)

        def cancel_transfer(self):
            if self.tool_job:
                self.cancel.setEnabled(False)
                self.transfer_text.setText("Cancelling safely…")
                self.tool_job.terminate()

        def run_tool(self, action, app=None, then=None):
            if self.tools_busy():
                return
            name = app.name if app else "AI apps"
            args = ["-u", str(CODING_MANAGER), action]
            if app:
                args.append(app.tool.key)
            proc = self.tool_job = QProcess(self)
            # The worker emits public progress lines only on stdout. Do not
            # display subprocess logs, paths, tokens or terminal output.
            proc.setStandardErrorFile(QProcess.nullDevice())
            message = ""

            def progress():
                nonlocal message
                while proc.canReadLine():
                    message = bytes(proc.readLine()).decode("utf-8", "replace").strip()[:400]
                    if self.cancel.isEnabled():
                        self.transfer_text.setText(f"{name}  ·  {message}")
                        percent = re.search(r"\((\d{1,3})%\)", message)
                        self.meter.setRange(0, 100 if percent else 0)
                        if percent:
                            self.meter.setValue(min(100, int(percent[1])))

            def finish(success):
                if self.tool_job is not proc:
                    return
                progress()
                cancelled = not self.cancel.isEnabled()
                self.tool_job = None
                proc.deleteLater()
                self.transfer.hide()
                apps.update(coding_catalog())
                if action in ("install", "update", "remove", "shortcut", "unshortcut") and menu_session():
                    QProcess.startDetached("/usr/bin/python3", ["-I", str(MENU_HELPER), "sync"])
                self.redraw()
                if cancelled and (then or not success):
                    self.hint(f"Cancelled the request for {name}.")
                elif success and then:
                    then(apps[app.id])
                elif not success:
                    prompt = QMessageBox(self)
                    prompt.setWindowTitle(name)
                    prompt.setTextFormat(Qt.TextFormat.PlainText)
                    prompt.setText(message or f"Couldn’t complete the request for {name}.")
                    prompt.setStandardButtons(QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Cancel)
                    if prompt.exec() == QMessageBox.StandardButton.Retry:
                        self.run_tool(action, app, then)
                else:
                    self.hint(message or f"Request sent for {name}.")
                self.expire.start(8000)

            proc.readyReadStandardOutput.connect(progress)
            proc.finished.connect(lambda code, status: finish(code == 0 and status == QProcess.ExitStatus.NormalExit))
            proc.errorOccurred.connect(lambda e: finish(False) if e == QProcess.ProcessError.FailedToStart else None)
            self.cancel.setEnabled(True)
            self.cancel.setVisible(action in ("install", "update", "check"))
            self.transfer_text.setText(f"Preparing {name}…")
            self.meter.setRange(0, 0)
            self.transfer.show()
            QTimer.singleShot(0, self.redraw)
            proc.start("/usr/bin/python3", args)

        def confirm_tool(self, app, action):
            missing = action == "install" and not app.tool.web and tools.needs_dependencies()
            if action == "remove":
                text = ("Remove the ARM64 desktop package? The web app remains available in AI." if app.tool.chat else
                        "Remove the managed app? Your projects and account settings will be kept.")
            else:
                size = f"  ·  {app.size / 1048576:.1f} MiB download" if app.size else ""
                if app.tool.chat:
                    text = (f"{CODING[app.tool.key][0]} · ARM64 desktop package\n{tool_version(app)}{size}\n\n"
                            "The desktop package runs with access to your Linux files. "
                            "It needs a supported Linux sandbox. Open it from the app’s details.")
                else:
                    text = f"{app.source}\n{tool_version(app)}{size}\n\n{app.details}"
                if tools.is_proot():
                    text += "\nPRoot can block browser and command sandboxes."
                if action == "install":
                    if missing:
                        text += ("\n\nThis will also install Git, ripgrep, Bubblewrap and required desktop libraries from Debian."
                                 if allow_install else
                                 "\n\nSome Debian packages are missing. Install Git, ripgrep, bubblewrap and "
                                 "any required desktop libraries in this imported system before opening the tool.")
                    text += "\n\nDaily updates start enabled. You can turn them off under Updates."
            choice = QMessageBox.question(self, f"{action.capitalize()} {app.name}?", text,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if choice == QMessageBox.StandardButton.Yes:
                if missing and allow_install:
                    if self.manage(CODING_DEPS):
                        self.pending_tool = app
                        self.tool_deadline = time.monotonic() + 900
                else:
                    self.run_tool(action, app)

        def updates(self):
            self.count.setText("Debian 13  ·  ARM64")
            content = QWidget()
            rows = layout(content, margin=(22, 0, 22, 16), spacing=12)
            group = frame("group")
            rows.addWidget(group)
            summary = layout(group, margin=(16, 16, 16, 16), spacing=10)
            head = QHBoxLayout()
            badge = QLabel()
            badge.setPixmap(tiles["Updates"].pixmap(44, 44))
            head.addWidget(badge)
            head.addSpacing(6)
            description = QVBoxLayout()
            description.addWidget(label("System updates", "groupHeading"))
            description.addWidget(label("Debian packages and installed compatibility tools", "sub", True))
            head.addLayout(description, 1)
            summary.addLayout(head)
            actions = QHBoxLayout()
            summary.addLayout(actions)

            def control(text, operation, enabled=True):
                button = QPushButton(text)
                button.setObjectName("action")
                button.setFixedHeight(32)
                button.setEnabled(enabled and not self.working())
                button.clicked.connect(lambda: self.manage(operation))
                return button

            actions.addWidget(control("Check for updates", "check"))
            items, shared = self.plan or ([], 0)
            actions.addWidget(control("Update all", "update", bool(items or shared)))
            actions.addStretch()
            automatic = frame("group")
            rows.addWidget(automatic)
            auto = layout(automatic, QHBoxLayout, (16, 14, 16, 14), 10)
            copy = QVBoxLayout()
            windows = HANGOVER in apps and apps[HANGOVER].installed and HANGOVER_INFO.with_name("managed").is_file()
            update_title = "Automatic Debian updates"
            copy.addWidget(label(update_title, "name", True))
            subtitle = label("Daily while running. Manage Reef and Windows Apps updates in session settings.", "sub")
            subtitle.setWordWrap(True)
            copy.addWidget(subtitle)
            auto.addLayout(copy, 1)
            enabled = self.state and self.state.automatic
            toggle = control(("On" if enabled else "Off") if self.state else "Pending",
                             "auto-off" if enabled else "auto-on", self.state is not None)
            toggle.setAccessibleName(update_title)
            toggle.setCheckable(True)
            toggle.setChecked(bool(enabled))
            auto.addWidget(toggle)

            if REEF in apps:
                rows.addWidget(self.row(apps[REEF], False))
            if windows:
                rows.addWidget(self.row(apps[HANGOVER], False))
            installed_tools = [app for app in apps.values() if app.has_package]
            if REAPER in apps and apps[REAPER].installed:
                rows.addWidget(label("REAPER updates from Cockos", "groupHeading"))
                rows.addWidget(self.row(apps[REAPER], False))
            if installed_tools:
                self.tool_summary(rows)
                for app in installed_tools:
                    rows.addWidget(self.row(app, False))
            if self.working():
                title = "Waiting for the package service…" if self.awaiting else operation_message(self.state)
            elif self.scan_failed:
                title = "Couldn’t read available updates. Check for updates to retry."
            elif self.plan is None:
                title = "Reading installed versions…"
                if not self.scan:
                    self.scan = Scan(self.revision)
                    self.scan.finished.connect(self.scanned)
                    self.scan.start()
            elif not items and not shared:
                title = "No updates in the current package lists"
            else:
                title = f"{len(items)} ARM64 packages"
                if shared:
                    title += f"  ·  {shared} architecture-independent packages"
            heading = label(title, "groupHeading")
            heading.setWordWrap(True)
            rows.addWidget(heading)
            if ARTCRAFT_INFO.with_name("unavailable").is_file():
                notice = label("Couldn’t check ArtCraft. Check for updates again when online.", "sub")
                notice.setWordWrap(True)
                rows.addWidget(notice)
            if not self.working() and items:
                # Keep large system updates scrollable without constructing
                # hundreds of individual app cards and icon pixmaps.
                group = frame("group")
                rows.addWidget(group)
                details = layout(group, margin=(16, 14, 16, 14), spacing=6)
                versions = "\n".join(f"{pkg}   ·   {old or 'New'}  →  {new}" for pkg, old, new in items)
                listing = label(versions)
                listing.setWordWrap(True)
                listing.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                details.addWidget(listing)
            rows.addStretch()
            self.scroll.setWidget(content)
            self.hint()

        def hint(self, message=""):
            if not message and not self.working() and self.expire.isActive():
                # Keep terminal results readable while a fresh local plan
                # arrives or the user navigates to the installed app.
                return
            self.expire.stop()
            if self.awaiting:
                message = "Waiting for the package service…"
            elif self.working():
                message = operation_message(self.state)
            if not message:
                if self.current == "Offline" and not self.search.text():
                    message = "Available without a connection. Installs apply only to your Linux account."
                elif self.current == "Cutefish" and not self.search.text():
                    message = "Apps and optional components for your Cutefish desktop."
                elif self.current == "AI" and not self.search.text():
                    message = "Tools run as your desktop account. Review requests before granting access to files."
                elif self.current == "ArtCraft" and not self.search.text():
                    message = "Native ARM64 apps from ArtCraft. Search by app name or Adobe equivalent."
                elif not index_ready:
                    message = INDEX_HINT
                elif not allow_install:
                    message = "Use the terminal to install Debian packages on this imported system."
                elif self.on_updates():
                    message = "Check for updates to refresh the lists. Held packages stay unchanged."
                else:
                    message = "You can keep using Cutefish while Debian installs apps."
            self.status.original = message
            self.status.setToolTip(message)
            self.status.setText(self.status.fontMetrics().elidedText(
                message, Qt.TextElideMode.ElideRight, max(200, self.status.width() - 44)))

        def highlight(self, app):
            banner = Feature()
            banner.setFixedHeight(148)
            banner.setAccessibleName("View Krita")
            banner.setCursor(Qt.CursorShape.PointingHandCursor)
            banner.clicked.connect(lambda: self.details(app))
            box = layout(banner, margin=(22, 15, 10, 14), spacing=2)
            for text, style in (("FEATURED APP", "kicker"), ("Krita", "featureName"),
                                ("Digital painting and illustration", "featureText")):
                box.addWidget(label(text, style))
            box.addStretch()
            more = label("View app", "more")
            more.setAlignment(Qt.AlignmentFlag.AlignCenter)
            more.setFixedSize(86, 27)
            box.addWidget(more)
            for widget in banner.findChildren(QLabel):
                widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            return banner

        def refresh(self):
            self.debounce.stop()
            query = self.search.text().strip().casefold()
            section = self.current
            self.heading.setText("Search results" if query else section)
            if self.on_updates():
                return self.updates()
            # One T3 window and launcher. Show the bundled server only if
            # it is the user's sole install. Updates still manages both.
            bundled = apps.get("coding:t3")
            standalone = apps.get("coding:t3-web")
            hidden = standalone if bundled and bundled.installed and not (standalone and standalone.installed) else bundled
            choices = [a for a in apps.values() if a is not hidden]
            error = ""
            if self.reef_office:
                self.heading.setText("LibreOffice for Linux · ARM64")
                choices = reef_office_choices(choices)
            elif query:
                choices = [a for a in choices if a.matches(query)]
                if len(query) > 1:
                    try:
                        seen = {a.id for a in choices if a.repo}
                        choices.extend(a for a in repository(query) if a.id not in seen)
                    except (OSError, StoreError, ValueError, sqlite3.Error):
                        error = "Debian search unavailable. Choose Check for updates in Updates."
                choices.sort(key=lambda a: (a.id != query, not a.name.casefold().startswith(query),
                                            a.id == query and not a.installed))
            elif section == "Installed":
                choices = [a for a in choices if a.installed]
                try:
                    seen = {a.id for a in choices if a.repo}
                    choices.extend(a for a in installed_desktop_apps() if a.id not in seen)
                except (OSError, sqlite3.Error, subprocess.SubprocessError):
                    error = "Could not list additional Debian applications."
            elif section == "Cutefish":
                choices = [apps[key] for key in RUNTIMES if key in apps] + [a for a in choices if a.bundled]
            elif section == "Offline":
                choices = [a for a in choices if not a.repo and not a.bundled and not a.tool]
            elif section == "Discover":
                choices = [a for a in choices if a.repo and a.version and a.id not in RUNTIMES
                           and not a.artcraft and not a.local_deb]
            else:
                choices = [a for a in choices if a.category == section or (a.artcraft and a.artcraft.category == section)]
            content = QWidget()
            rows = layout(content, margin=(22, 0, 22, 16))
            coding = section == "AI" and not query and tools is not None
            if coding:
                self.tool_summary(rows)
            featured = not query and section == "Discover"
            count = len(choices)
            self.count.setText(("Debian 13  ·  ARM64  ·  " if featured else "") +
                               (f"{count} picks" if featured else f"{count} result" + ("s" if count != 1 else "")))
            if featured and choices:
                hero = next((a for a in choices if a.id == "krita"), None)
                if hero:
                    rows.addWidget(self.highlight(hero))
                title = label("Popular apps", "groupHeading")
                title.setFixedHeight(46)
                rows.addWidget(title)
            if not choices:
                rows.addStretch()
                empty = "No matches. Try another app or package name." if query else "No apps in this category."
                tip = label(empty if index_ready else INDEX_HINT, "sub")
                tip.setWordWrap(True)
                tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
                rows.addWidget(tip)
            else:
                columns = 2 if featured and self.width() >= 875 else 1
                # Bounded groups keep the white surfaces and fine separators
                # of Settings while letting discovery scroll through all apps.
                stride = 6 if featured else 12
                if coding:
                    groups = [
                        ("Web apps", [a for a in choices if a.tool and a.tool.chat]),
                        ("Coding workspaces", [a for a in choices if a.tool and a.tool.desktop and not a.tool.chat]),
                        ("Terminal tools", [a for a in choices if a.tool and not a.tool.desktop]),
                        ("", [a for a in choices if not a.tool]),
                    ]
                else:
                    groups = [("More from Debian" if featured and start == stride else "", choices[start:start + stride])
                              for start in range(0, len(choices), stride)]
                for index, (heading, members) in enumerate(groups):
                    if not members:
                        continue
                    if heading:
                        title = label(heading, "groupHeading")
                        title.setFixedHeight(36 if coding else 46)
                        rows.addWidget(title)
                    elif index:
                        rows.addSpacing(12)
                    group = frame("group")
                    grid = layout(group, QGridLayout)
                    for col in range(columns):
                        grid.setColumnStretch(col, 1)
                    for i, app in enumerate(members):
                        row, col = divmod(i, columns)
                        if row:
                            divider = frame("divider")
                            divider.setFixedHeight(1)
                            grid.addWidget(divider, row * 2 - 1, col)
                        grid.addWidget(self.row(app, columns == 2), row * 2, col)
                    rows.addWidget(group)
            rows.addStretch()
            self.scroll.setWidget(content)
            self.scroll.verticalScrollBar().setValue(0)
            self.hint(error)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if (event.oldSize().isValid() and (event.oldSize().width() >= 875) != (self.width() >= 875)
                    and self.current == "Discover" and not self.search.text()):
                self.refresh()

        def row(self, app, compact):
            item = QWidget()
            if app.tool:
                card = layout(item, margin=(8, 4, 14, 10), spacing=4)
                line = QHBoxLayout()
                card.addLayout(line)
            else:
                item.setFixedHeight(69)
                line = layout(item, QHBoxLayout, (8, 0, 14, 0), 6)
            info = QPushButton()
            info.setAccessibleName(f"Details for {app.name}")
            info.setToolTip(app.description)
            info.setObjectName("info")
            info.setFixedHeight(61)
            info.setMinimumWidth(1)
            info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            info.clicked.connect(lambda: self.details(app))
            line.addWidget(info, 1)
            contents = layout(info, QHBoxLayout, (6, 0, 0, 0), 12)
            contents.addWidget(AppIcon(app, 44))
            detail = QVBoxLayout()
            detail.setSpacing(3)
            detail.addStretch()
            detail.addWidget(label(app.name, "name", True))
            subtitle = app.category if compact else app.description
            if self.search.text() or self.current == "Installed":
                subtitle = f"{app.source}  ·  {subtitle}"
            if app.id == REAPER and app.installed:
                subtitle = f"{app.source}  ·  {app.version}"
                if app.reaper_latest and app.reaper_latest != app.version:
                    subtitle += " → " + app.reaper_latest
            if app.tool:
                subtitle = tool_version(app) or app.description
                if app.tool.chat:
                    subtitle = ("Desktop package · " + subtitle if self.on_updates() else
                                tools.CHAT_URLS[app.tool.key].removeprefix("https://").rstrip("/"))
                if self.on_updates() and app.tool.key in ("t3", "t3-web"):
                    edition = "Bundled server" if app.tool.key == "t3" else "Standalone server"
                    subtitle = f"{edition} · {subtitle}"
            detail.addWidget(label(subtitle, "sub", True))
            if app.tool and app.tool.opens:
                detail.addWidget(label("Opens " + app.tool.opens, "sub", True))
            detail.addStretch()
            contents.addLayout(detail, 1)
            for widget in info.findChildren(QLabel):
                widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            if app.tool:
                if app.tool.chat and not self.on_updates():
                    line.addWidget(self.action(app, "Remove shortcut" if app.tool.shortcut else "Add shortcut"))
                elif app.has_package:
                    if app.tool.latest and app.tool.latest != app.version:
                        line.addWidget(self.action(app, "Update"))
                    controls = QHBoxLayout()
                    controls.addSpacing(11)
                    toggle = QCheckBox("Automatic updates")
                    toggle.setAccessibleName(f"Automatic updates for {app.name}")
                    toggle.setChecked(app.tool.automatic)
                    toggle.setEnabled(not self.tools_busy() and not app.tool.busy)
                    toggle.clicked.connect(lambda on: self.run_tool("auto-on" if on else "auto-off", app))
                    controls.addWidget(toggle)
                    controls.addStretch()
                    if app.tool.terminal and (app.tool.desktop or app.tool.opens):
                        controls.addWidget(self.action(app, "Terminal"))
                    controls.addWidget(self.action(app, "Remove package" if app.tool.chat else "Remove"))
                    card.addLayout(controls)
                if app.tool.message:
                    note = label(app.tool.message, "sub")
                    note.setWordWrap(True)
                    note.setContentsMargins(11, 0, 0, 0)
                    card.addWidget(note)
            elif app.installed and not app.bundled and not app.repo:
                if app.id == REAPER and allow_install:
                    if self.on_updates():
                        toggle = QCheckBox("Automatic updates")
                        toggle.setAccessibleName("Automatic updates for REAPER")
                        toggle.setChecked(app.reaper_automatic)
                        toggle.toggled.connect(lambda checked: self.request(app, "auto-on" if checked else "auto-off"))
                        line.addWidget(toggle)
                        line.addWidget(self.action(app, "Check"))
                    if app.reaper_latest and app.reaper_latest != app.version:
                        line.addWidget(self.action(app, "Update"))
                line.addWidget(self.action(app, "Remove"))
            line.addWidget(self.action(app))
            return item

        def action(self, app, title=""):
            if not title and allow_install and needs_office_backend(app):
                button = QPushButton("Add Wayland")
                button.setObjectName("action")
                button.setFixedHeight(29)
                button.setToolTip("Install libreoffice-gtk3 to open LibreOffice in Cutefish")
                button.setEnabled(not self.working())
                button.clicked.connect(lambda: self.request(
                    App("libreoffice-gtk3", "LibreOffice Wayland support", "", "", bundled=False,
                        repo=True, architecture="arm64"), "install"))
                return button
            if not title:
                if app.tool and app.tool.chat:
                    title = "Open"
                elif app.installed:
                    if app.tool and not app.tool.desktop and not app.tool.opens:
                        title = "Terminal"
                    else:
                        title = "Open" if app.can_open else "Installed"
                else:
                    title = "Use terminal" if app.repo and not allow_install else "Install"
            button = QPushButton(title)
            button.setAccessibleName(f"{title} {app.name}")
            if title == "Open" and app.tool and app.tool.opens:
                button.setToolTip("Open " + app.tool.opens)
            if title == "Open" and app.tool and app.tool.chat:
                button.setToolTip("Open " + tools.CHAT_URLS[app.tool.key] + " in its own Firefox window")
            if title == "Add shortcut":
                button.setToolTip("Add to the Cutefish launcher without downloading the desktop package")
            if title == "Remove shortcut":
                button.setToolTip("Keep your account, files and installed packages")
            if title == "Terminal":
                button.setToolTip(f"Run {app.name} directly in Cutefish Terminal")
            button.setObjectName("remove" if title.startswith("Remove") else "action")
            button.setFixedHeight(29)
            if app.tool and (self.tools_busy() or app.tool.busy):
                button.setEnabled(False)
            elif title == "Installed" or (app.repo and title == "Install" and self.working()):
                button.setEnabled(False)
            elif title == "Use terminal":
                button.clicked.connect(lambda: self.details(app))
            else:
                action = {"Terminal": "console", "Add shortcut": "shortcut", "Remove shortcut": "unshortcut",
                          "Install desktop package": "install", "Open desktop package": "native",
                          "Install standalone server": "install",
                          "Remove package": "remove", "Open with compatibility": "compatible"}.get(title, title.lower())
                button.clicked.connect(lambda: self.request(app, action))
            return button

        def details(self, app):
            dialog = QDialog(self)
            dialog.setWindowTitle(app.name)
            dialog.setMinimumWidth(382)
            dialog.setMaximumWidth(498)
            box = layout(dialog, margin=(24, 20, 24, 20), spacing=12)
            head = QHBoxLayout()
            head.addWidget(AppIcon(app, 64))
            head.addSpacing(9)
            names = QVBoxLayout()
            names.addWidget(label(app.name, "groupHeading", True))
            names.addWidget(label(app.source, "sub"))
            head.addLayout(names, 1)
            box.addLayout(head)
            outer = box
            desktop = menu_desktop_id(app) if app.installed and menu_session() else None
            if desktop:
                # Keep Close and Open reachable even with long diagnostic
                # text or optional coding package controls on a small display.
                area = self.scroller(outer)
                body = QWidget()
                box = layout(body, margin=(0, 0, 8, 0), spacing=12)
            text = label((app.details or app.description)[:520])
            text.setWordWrap(True)
            box.addWidget(text)
            if app.id == REAPER and app.installed and allow_install:
                box.addWidget(label(f"Installed version   {app.version}", "sub"))
                change = QPushButton("Restore previous layout" if app.reapertino else "Apply ReaPertino Dark 13")
                change.setEnabled(not self.working() and not self.job)
                change.clicked.connect(lambda: dialog.done(2))
                box.addWidget(change)
                toggle = QCheckBox("Check and update daily at session startup")
                toggle.setChecked(app.reaper_automatic)
                toggle.toggled.connect(lambda checked: self.request(app, "auto-on" if checked else "auto-off"))
                toggle.toggled.connect(dialog.accept)
                box.addWidget(toggle)
                check = self.action(app, "Check")
                check.setText("Check for updates")
                check.clicked.connect(dialog.accept)
                box.addWidget(check)
            if app.tool and not app.tool.web:
                def option(title):
                    button = self.action(app, title)
                    button.clicked.connect(dialog.accept)
                    return button

                if app.tool.chat:
                    box.addWidget(label("Optional ARM64 desktop package", "groupHeading"))
                if app.has_package or not app.tool.chat:
                    version = label(tool_version(app) or "Check the latest release when installing.", "sub")
                    version.setWordWrap(True)
                    box.addWidget(version)
                if app.tool.chat:
                    if app.has_package:
                        box.addWidget(option("Open desktop package"))
                    else:
                        box.addWidget(option("Install desktop package"))
                if app.tool.key == "t3" and app.has_package and not apps["coding:t3-web"].installed:
                    standalone = self.action(apps["coding:t3-web"], "Install standalone server")
                    standalone.clicked.connect(dialog.accept)
                    box.addWidget(standalone)
                if (app.has_package and (app.tool.chat or app.tool.key == "codex")
                        and os.getenv("LUMINUX_KVM") == "1" and Path("/tmp/kvm_session.py").is_file()):
                    import kvm_session
                    if kvm_session.installed():
                        box.addWidget(option("Open with compatibility"))
                if app.has_package:
                    package_actions = QHBoxLayout()
                    check = QPushButton("Check for updates")
                    check.setEnabled(not self.tools_busy() and not app.tool.busy)
                    check.clicked.connect(lambda: self.run_tool("check", app))
                    check.clicked.connect(dialog.accept)
                    package_actions.addWidget(check)
                    if app.tool.chat:
                        if app.tool.latest and app.tool.latest != app.version:
                            package_actions.addWidget(option("Update"))
                        package_actions.addWidget(option("Remove package"))
                    box.addLayout(package_actions)
            if app.repo:
                size = f"   ·   {app.size / 1048576:.1f} MiB" if app.size else ""
                base = label(f"{app.id}   {app.version}{size}", "sub")
                base.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                base.setWordWrap(True)
                box.addWidget(base)
                if app.installed and (app.id in BROWSERS or app.id in {"firefox-esr", "epiphany-browser", "falkon"}):
                    choose = QPushButton("Default browser…")
                    choose.clicked.connect(self.browser_picker)
                    choose.clicked.connect(dialog.accept)
                    box.addWidget(choose)
                elif app.artcraft and app.installed and "zenity" not in installed_packages() and allow_install:
                    dialogs = QPushButton("Install GTK dialogs for all ArtCraft apps")
                    dialogs.setEnabled(not self.working())
                    dialogs.clicked.connect(lambda: self.request(
                        App("zenity", "ArtCraft GTK dialogs", "", "", bundled=False,
                            repo=True, architecture="arm64"), "install"))
                    dialogs.clicked.connect(dialog.accept)
                    box.addWidget(dialogs)
                elif app.id in OFFICE:
                    box.addWidget(label("Wayland support requires libreoffice-gtk3.", "sub"))
                elif app.id not in RUNTIMES and not app.artcraft:
                    box.addWidget(label("Some packages need a terminal or an X11 desktop.", "sub"))
                if not app.installed:
                    note = ("You can keep using Cutefish during installation. "
                            "Dependencies may require additional space." if allow_install else
                            "Copy the package name above to install it in the terminal.")
                    explain = label(note, "sub")
                    explain.setWordWrap(True)
                    box.addWidget(explain)
            if desktop:
                box.addWidget(MenuDetails(desktop, dialog))
                box.addStretch()
                area.setWidget(body)
                dialog.resize(470, min(500, dialog.screen().availableGeometry().height() - 72))
            actions = QHBoxLayout()
            actions.addStretch()
            close = QPushButton("Close")
            close.clicked.connect(dialog.reject)
            close.setDefault(True)
            actions.addWidget(close)
            if app.tool and app.tool.chat:
                shortcut = self.action(app, "Remove shortcut" if app.tool.shortcut else "Add shortcut")
                shortcut.clicked.connect(dialog.accept)
                actions.addWidget(shortcut)
            if app.tool and app.installed and app.tool.terminal and (app.tool.desktop or app.tool.opens):
                console = self.action(app, "Terminal")
                console.clicked.connect(dialog.accept)
                actions.addWidget(console)
            if app.installed or allow_install or not app.repo:
                button = self.action(app)
                button.clicked.connect(dialog.accept)
                actions.addWidget(button)
            outer.addLayout(actions)
            choice = dialog.exec()
            dialog.deleteLater()
            if choice == 2 and app.id == REAPER and app.installed and allow_install:
                if app.reapertino:
                    title = "Restore previous layout?"
                    note = ("Close REAPER first. ReaPertino will use its backup to restore your earlier layout, "
                            "panels, startup scripts, toolbars and context menus. Your keyboard shortcuts, "
                            "mouse and audio settings stay unchanged.")
                    action = "restore-layout"
                else:
                    title = "Apply ReaPertino Dark 13?"
                    note = ("Close REAPER first. ReaPertino will back up your current settings and apply the "
                            "Dark 13 layout, panels, startup scripts, custom toolbars and context menus. "
                            "Your keyboard shortcuts, mouse and audio settings stay unchanged.")
                    action = "apply-layout"
                if self.approve_package(title, note):
                    self.request(app, action)

        def approve_package(self, title, message):
            # A request stays inside this window until explicitly accepted.
            # No URL or free-form response is sent to the host.
            box = QMessageBox(self)
            box.setWindowTitle(title)
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setText(message)
            box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.button(QMessageBox.StandardButton.Yes).setShortcut(QKeySequence("Y"))
            box.exec()
            accepted = box.clickedButton() == box.button(QMessageBox.StandardButton.Yes)
            box.deleteLater()
            return accepted and not self.working() and not self.job

        def request(self, app, action):
            if self.job:
                return
            if app.tool:
                if app.tool.chat and action in ("open", "shortcut", "unshortcut"):
                    self.run_tool("web" if action == "open" else action, app)
                elif action in ("native", "compatible") and app.has_package:
                    self.run_tool(action, app)
                elif action == "install" and not app.tool.web:
                    self.run_tool("check", app, then=lambda current: self.confirm_tool(current, action))
                elif action == "console":
                    if app.installed and app.tool.terminal:
                        self.run_tool(action, app)
                elif action == "open":
                    self.run_tool(action, app)
                else:
                    self.confirm_tool(app, action)
                return
            if action == "install" and app.repo:
                if self.working():
                    self.hint()
                    return
                note = {
                    REEF: "Download the closed-source Reef runtime, WebKit and Toolkit from Cutefish and dependencies from Debian. Only open trusted apps.",
                    HANGOVER: "Download Hangover and Wine Mono (335 MB) from GitHub and dependencies from Debian. Allow 3 GiB free. Only open trusted Windows programs.",
                    "brave-browser": "Install Brave Stable from its signed ARM64 repository and dependencies from Debian. Allow 2 GiB free.",
                }.get(app.id, f"Install {app.id} and its required dependencies from Debian?")
                if app.artcraft:
                    note = (f"Download {app.name} for ARM64 from ArtCraft on GitHub with Debian dependencies. "
                            f"The bundled release is {app.version} ({app.size / 1048576:.1f} MiB). "
                            "Luminux checks for newer signed releases and verifies the package checksum. "
                            "With global menus on, a matching unofficial Luminux editor downloads separately "
                            "when available. See Global menus in Details for progress. Allow 2 GiB free.")
                if not self.approve_package(f"Install {app.name}?", note):
                    return
                if self.state:
                    self.awaiting = time.monotonic() + 12
            if action == "remove":
                choice = QMessageBox.question(self, f"Remove {app.name}?",
                    "This removes the app and its launcher. Your documents and preferences will be kept.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if choice != QMessageBox.StandardButton.Yes:
                    return
            progress = {"install": "Requesting" if app.repo else "Installing", "remove": "Removing", "open": "Opening",
                        "apply-layout": "Applying ReaPertino to", "restore-layout": "Restoring the layout for",
                        "check": "Checking", "update": "Updating", "auto-on": "Configuring", "auto-off": "Configuring"}
            self.hint(f"{progress[action]} {app.name}…")
            self.scroll.setEnabled(False)
            self.job = Transaction(app, action)
            self.job.finished.connect(self.completed)
            self.job.start()

        def completed(self):
            job, self.job = self.job, None
            self.scroll.setEnabled(True)
            if job.action != "open":
                if job.error:
                    self.awaiting = None
                if job.app.id == REAPER:
                    apps.update(reaper_catalog())
                self.redraw()
            result = {"install": "installed", "remove": "removed", "open": "launched", "update": "updated",
                      "apply-layout": "now uses ReaPertino Dark 13.", "restore-layout": "layout restored.",
                      "check": "checked", "auto-on": "automatic updates enabled", "auto-off": "automatic updates disabled"}
            message = f"{job.app.name} {result[job.action]}"
            if job.app.id == REAPER and job.action == "check":
                current = apps[REAPER]
                message = ("REAPER is up to date." if current.version == current.reaper_latest
                           else f"REAPER {current.reaper_latest} is available.")
            if job.action == "open" and (job.app.artcraft or job.app.id == REAPER):
                message = f"Starting {job.app.name}…"
            if job.action == "open" and job.app.repo and job.app.id in BROWSERS:
                message = f"Starting {job.app.name} on Wayland…"
            if job.app.repo and job.action == "install":
                prefix = ARTCRAFT_INSTALL if job.app.artcraft else "install-"
                message = (operation_message(self.state) if self.state and self.state.action == prefix + job.app.id
                           else f"Preparing to install {job.app.name}…")
            self.hint(job.error or message)
            self.expire.start(6000)
            job.deleteLater()

        def closeEvent(self, event):
            if self.job or self.scan or self.tool_job:
                event.ignore()
                self.hint("Finishing the current request…")
            else:
                super().closeEvent(event)

    prefs = QSettings(str(Path.home() / ".config/cutefish/services.conf"), QSettings.Format.IniFormat)
    default_dark = qt.palette().window().color().lightness() < 128
    active_dark = None

    def apply_theme():
        nonlocal active_dark
        prefs.sync()
        dark = prefs.value("Appearance/DarkMode", default_dark, type=bool)
        if active_dark == dark:
            return
        active_dark = dark
        if dark:
            bg, rail, card, fg, muted, divider, hover, chosen, accent, tint, remove = (
                "#1d1d1e", "#28292b", "#2c2c2e", "#f4f5f6", "#b7bbc4", "#414246", "#37383b",
                "#484a4f", "#75baff", "#233e5b", "#ff918d")
        else:
            bg, rail, card, fg, muted, divider, hover, chosen, accent, tint, remove = (
                "#f5f6fa", "#e3e7ec", "#ffffff", "#232631", "#656c7d", "#e9ebef", "#eff2f6",
                "#cdd2d9", "#0964d4", "#eaf2ff", "#c93640")
        qt.setStyleSheet(f"""
            QWidget {{ color:{fg}; font-size:13px; }}
            #store, QDialog {{ background:{bg}; }}
            QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; }}
            #side {{ background:{rail}; }}
            #group {{ background:{card}; border-radius:14px; }}
            #divider {{ background:{divider}; margin-left:62px; margin-right:14px; }}
            #caption {{ color:{muted}; font-size:12px; font-weight:600; padding-left:8px; }}
            #heading {{ font-size:21px; font-weight:700; }}
            #groupHeading {{ font-size:16px; font-weight:600; }}
            #name {{ font-size:14px; font-weight:600; }}
            #sub, #status {{ font-size:12px; color:{muted}; }}
            #status {{ padding:0 22px; border-top:1px solid {divider}; }}
            #kicker {{ font-size:11px; color:#e6e4ff; font-weight:600; letter-spacing:1px; }}
            #featureName {{ color:white; font-size:27px; font-weight:700; }}
            #featureText {{ color:white; font-size:13px; }}
            #more {{ border-radius:13px; color:#393589; background:white; font-weight:600; font-size:12px; }}
            QLineEdit {{ border-radius:15px; padding:0 6px; border:1px solid transparent;
                         background:{card}; selection-background-color:#207bff; selection-color:white; }}
            QPushButton {{ background:{card}; border-radius:12px; padding:4px 12px;
                           border:1px solid transparent; }}
            QPushButton:hover {{ background:{hover}; }}
            QPushButton#nav {{ padding:0 6px; text-align:left; background:transparent; border-radius:9px; }}
            QPushButton#nav:hover, QPushButton#info:hover {{ background:{hover}; }}
            QPushButton#nav:checked {{ background:{chosen}; }}
            QPushButton#info {{ background:transparent; padding:0; }}
            QPushButton#action {{ min-width:52px; font-size:12px; font-weight:600; padding:0 10px;
                                  border-radius:14px; color:{accent}; background:{tint}; }}
            QPushButton#action:hover, QPushButton#action:checked {{ color:white; background:#0964d4; }}
            QPushButton#action:disabled {{ color:{muted}; background:{bg}; }}
            QPushButton#remove {{ color:{remove}; font-size:12px; padding:0 7px; }}
            QLineEdit:focus, QPushButton:focus {{ border-color:{accent}; }}
            QScrollBar:vertical {{ background:transparent; width:8px; }}
            QScrollBar::handle:vertical {{ background:{chosen}; border-radius:4px; min-height:32px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
        """)

    apply_theme()
    store = Store()
    palette_timer = QTimer(store)
    palette_timer.timeout.connect(apply_theme)
    palette_timer.start(2000)
    store.show()
    if deb is not None:
        QTimer.singleShot(0, lambda: store.open_deb(deb))
    if firefox and allow_install:
        browser = apps.get("firefox-esr")
        if browser and browser.repo and not browser.installed:
            QTimer.singleShot(0, lambda: store.request(browser, "install"))
    if compatibility and initial == "AI":
        QTimer.singleShot(0, store.kvm_browser)
    return qt.exec()


def main():
    parser = argparse.ArgumentParser(description="Luminux App Store")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--index", metavar="DIRECTORY")
    actions.add_argument("--refresh-index", action="store_true")
    actions.add_argument("--sync-icons", action="store_true")
    actions.add_argument("--updates", action="store_true")
    actions.add_argument("--deb", metavar="FILE")
    actions.add_argument("--search", metavar="QUERY")
    actions.add_argument("--reef-libreoffice", action="store_true")
    actions.add_argument("--compatibility", action="store_true")
    actions.add_argument("--firefox", action="store_true")
    for action in ("install", "remove", "open"):
        actions.add_argument("--" + action, metavar="ID")
    args = parser.parse_args()
    try:
        if vars(args).pop("sync_icons"):
            sync_icons()
            return 0
        if vars(args).pop("refresh_index"):
            build_index(STORE, refresh=True)
            return 0
        index = vars(args).pop("index")
        if index:
            build_index(index)
            return 0
        apps = catalog()
        updates = vars(args).pop("updates")
        query = vars(args).pop("search")
        reef_office = vars(args).pop("reef_libreoffice")
        compatibility = vars(args).pop("compatibility")
        firefox = vars(args).pop("firefox")
        deb = vars(args).pop("deb")
        for action, key in vars(args).items():
            if key is not None:
                if key not in apps:
                    raise StoreError("Unknown app.")
                perform(apps[key], action)
                return 0
        return window(apps, updates, query, reef_office, compatibility, firefox, deb)
    except (StoreError, OSError, KeyError, TypeError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"App Store: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
