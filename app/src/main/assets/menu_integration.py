#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged Cutefish application inventory and session exporter policy.

Publisher files are inputs only. Discovery never runs Exec, ldd, a plugin, or
package scripts. GTK 3 uses its own module list plus org.gtk.Settings so
launchers, shell commands and D-Bus launches share the same policy.
"""
import configparser
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time

SCHEMA = 1
PROFILE_VERSION = 6
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "luminux/menu-preferences.json"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "luminux/menus.json"
RUNTIME = Path(os.getenv("XDG_RUNTIME_DIR", "/tmp/w")) / "luminux-menus"
DPKG = Path("/var/lib/dpkg/status")
MODULE = Path("/tmp/luminux-menu-gtk3.so")
PARTIAL = "Partially integrated"
FAILED = "Integration failed"
NATIVE = "Native"
FULL = "Fully integrated"
UNSUPPORTED = "Unsupported"
# Higher specificity first. A wrapper or link can have evidence for multiple
# toolkits. Profiles describe capability, never a claim that a menu worked.
PROFILES = (
    ("Cutefish", r"libcutefish|^cutefish-|/luminux-cutefish/.*cutefish-", "main-menu-v1",
     "Cutefish client. The application controls its own menu."),
    ("ArtCraft / egui", r"ai\.storyteller\.", "craft-menu",
     "Publisher builds draw their own menus. A matching native editor build is required."),
    ("Windows", r"wine(64)?(\.exe)?$|\.exe$|hangover|luminux-windows", "local",
     "The compatibility layer does not expose a per-window Win32 menu."),
    ("Flatpak", r"^flatpak$|^x-flatpak=", "sandbox",
     "Only exports already permitted by the sandbox can reach the desktop."),
    ("AppImage", r"\.appimage$|^x-appimage-", "bundle",
     "The bundle must expose its own compatible menu."),
    ("LibreOffice", r"libreoffice|soffice", "vcl",
     "The GTK 3 VCL backend can supply a menu. Check the running document window."),
    ("Firefox", r"firefox|libxul|mozilla|libmozgtk", "local",
     "The browser draws XUL menus. GTK file dialogs do not expose browser actions."),
    ("Electron", r"electron|app\.asar|libnode\.so", "dbusmenu",
     "Requires an application menu and a matching window export from Electron."),
    ("Chromium", r"chromium|chrome-sandbox|brave-browser|libchrome\.so", "dbusmenu",
     "Some builds export a window menu. Browser toolbars and page controls stay local."),
    ("JavaFX", r"javafx|libglass\.so", "local", "Requires an application-side JavaFX menu adapter."),
    ("Java / Swing", r"^javaw?$|\.jar$|libjvm|swing", "local",
     "Java applications need an explicit menu export. Swing cannot be inferred from GTK styling."),
    ("wxWidgets", r"libwx[_-]|wxgtk", "gtk3", "Only a mapped GTK 3 GtkMenuBar can be adapted."),
    ("KDE / Qt 6", r"libkf6|kf6-", "dbusmenu", "Waiting for the Qt platform theme to export this window."),
    ("KDE / Qt 5", r"libkf5|kf5-", "dbusmenu", "Waiting for the Qt platform theme to export this window."),
    ("Qt 6", r"libqt6|pyqt6|pyside6", "dbusmenu", "Requires a native QMenuBar and per-window DBusMenu."),
    ("Qt 5", r"libqt5|pyqt5|pyside2", "dbusmenu", "Requires a native QMenuBar and per-window DBusMenu."),
    ("GTK 4", r"libgtk-4|gtk4", "gmenu", "Only an exported GMenuModel is supported. Header buttons stay local."),
    ("GTK 3", r"libgtk-3|gtk3", "gtk3", "Waiting for a GtkMenuBar or application GMenu export."),
    ("GTK 2", r"libgtk-x11-2|gtk2", "local", "GTK 2 requires X11 and its own ABI-compatible exporter."),
    ("egui", r"egui|eframe", "local", "Custom-rendered commands need an application-side menu backend."),
    ("Unknown", r".*", "local", "No known export in the launcher or executable. Local controls are preserved."),
)
ID = re.compile(r"[^/\x00-\x1f\x7f]{1,240}\.desktop")


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()


def write(path, data):
    if not isinstance(data, str):
        data = json.dumps(data, sort_keys=True, separators=(",", ":"))
    with contextlib.suppress(OSError, UnicodeError):
        if path.read_text() == data:
            return
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        output.write(data)
    try:
        os.replace(output.name, path)
    finally:
        Path(output.name).unlink(missing_ok=True)


def load(path):
    try:
        obj = json.loads(path.read_bytes())
        if isinstance(obj, dict) and obj.get("schema") == SCHEMA:
            return obj
    except (OSError, ValueError, UnicodeError):
        pass
    return {}


def cached_inventory():
    # An interrupted update or a cache written by a different build must
    # never override saved choices or put user strings into GKeyFile keys.
    cache = load(CACHE)
    if cache.get("profile") != PROFILE_VERSION:
        return {}
    apps = cache.get("inventory")
    owners = cache.get("owners")
    if not isinstance(apps, list) or not isinstance(owners, dict):
        return {}
    if not all(isinstance(o, list) and len(o) == 3 and all(isinstance(v, str) for v in o)
               for o in owners.values()):
        return {}
    for app in apps:
        if not isinstance(app, dict) or not all(isinstance(app.get(k), str) for k in (
                "id", "name", "route", "reason", "toolkit", "version", "package", "executable", "command")):
            return {}
        if (not ID.fullmatch(app["id"]) or not isinstance(app.get("aliases"), list)
                or not isinstance(app.get("since"), int)
                or not all(isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x) for x in app["aliases"])):
            return {}
    return cache


def stamp(path):
    try:
        s = path.stat()
        return [s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]
    except (OSError, ValueError):
        return []


def libraries(path):
    """Bounded ELF32/64 PT_DYNAMIC walk. Never invoke an untrusted loader."""
    if not path:
        return []
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return []
            ident = f.read(16)
            if ident[:4] != b"\x7fELF" or ident[4:6] not in (b"\x02\x01", b"\x01\x01"):
                return []
            wide = ident[4] == 2
            def read(offset, fmt):
                f.seek(offset)
                return struct.unpack(fmt, f.read(struct.calcsize(fmt)))
            offset, = read(32 if wide else 28, "<Q" if wide else "<I")
            size, count = read(54 if wide else 42, "<HH")
            segments = []
            dynamic = None
            for i in range(min(count, 128)):
                p = read(offset + i * size, "<IIQQQQQQ" if wide else "<IIIIIIII")
                start, address, length = (p[2], p[3], p[5]) if wide else (p[1], p[2], p[4])
                if p[0] == 1:
                    segments.append((start, address, length))
                if p[0] == 2:
                    dynamic = (start, length)
            if not dynamic:
                return []
            needed, table, length = [], None, 0
            for i in range(0, min(dynamic[1], 65536), 16 if wide else 8):
                tag, value = read(dynamic[0] + i, "<QQ" if wide else "<II")
                if not tag:
                    break
                if tag == 1:
                    needed.append(value)
                elif tag == 5:
                    table = value
                elif tag == 10:
                    length = value
            for start, address, span in segments:
                if table is None or not address <= table < address + span:
                    continue
                names = []
                for index in needed[:256]:
                    if index < length and table + index < address + span:
                        f.seek(start + table - address + index)
                        names.append(f.read(256).split(b"\0")[0].decode("ascii", "ignore"))
                return names
    except (OSError, IndexError, ValueError, OverflowError, struct.error):
        pass
    return []


def directories():
    roots = [Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))]
    roots += [Path(p) for p in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":") if p]
    roots += [Path.home() / ".local/share/flatpak/exports/share", Path("/var/lib/flatpak/exports/share")]
    return list(dict.fromkeys(p / "applications" for p in roots if p.is_absolute()))


def packages():
    def query(*args):
        return subprocess.check_output(["/usr/bin/dpkg-query", *args], timeout=15,
                                       stderr=subprocess.DEVNULL, text=True, errors="replace").splitlines()
    if not DPKG.is_file():
        return {}
    versions = {}
    for line in query("-W", "-f=${Package}\t${db:Status-Status}\t${Version}\t${Depends}\n"):
        fields = line.split("\t")
        if len(fields) == 4 and fields[1] == "installed":
            versions[fields[0]] = (fields[2], fields[3])
    owners = {}
    try:
        matches = query("-S", "/usr/share/applications/*.desktop")
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return owners
    for line in matches:
        name, _, path = line.rpartition(": ")
        name = name.partition(":")[0]
        if name in versions:
            owners[path] = (name, *versions[name])
    return owners


def executable(line):
    words = shlex.split(line)
    if words and Path(words[0]).name == "env":
        words.pop(0)
        while words and ("=" in words[0] or words[0].startswith("-")):
            words.pop(0)
    if not words or "\x00" in words[0]:
        return None, ""
    name = words[0]
    found = shutil.which(name) if "/" not in name else name if name.startswith("/") else None
    return Path(found) if found else None, Path(name).name


def discover(path, ident, owner, old, force=False):
    fingerprint = [stamp(path), list(owner or ()), PROFILE_VERSION, str(path)]
    if old.get("fingerprint") == fingerprint and not force:
        exe = old.get("executable")
        if exe and stamp(Path(exe)) == old.get("binary"):
            return old
        if not exe and not shutil.which(old.get("command", "")):
            return old
    if not fingerprint[0] or fingerprint[0][1] > 512 * 1024 or not path.is_file():
        return None
    fields = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
    fields.read_string(path.read_text())
    entry = fields["Desktop Entry"]
    if entry.get("Type") != "Application" or any(entry.getboolean(k, False) for k in ("Hidden", "Terminal")):
        return None
    if not entry.get("Exec") and not entry.getboolean("DBusActivatable", False):
        return None
    program, name = executable(entry.get("Exec", ""))
    local = re.fullmatch(r"luminux-store-([a-z0-9-]+)\.desktop", ident)
    if local and entry.get("Exec") == "/opt/luminux-cutefish/current/usr/bin/luminux-store --open " + local[1]:
        program = path.parent.parent / "luminux-store" / local[1] / "app"
        name = local[1]
    package, version, depends = owner or ("", "", "")
    version = version or entry.get("X-AppImage-Version", "")
    # The Store launcher hands off to the publisher binary. Never derive the
    # policy alias from Python, which is shared by unrelated applications.
    reaper = (ident == "reaper.desktop" and entry.get("X-Luminux-Reaper") == "true"
              and entry.get("Exec") == "/usr/bin/python3 -I /tmp/reaper_store.py open -- %F")
    if reaper:
        current = path.parent.parent / "luminux-store/reaper/current"
        program, name = current / "REAPER/reaper", "reaper"
        with contextlib.suppress(OSError):
            generation = re.fullmatch(r"release-([1-9][0-9]?\.[0-9]{1,3})-[0-9a-f]{64}-[0-9a-f]{12}",
                                      os.readlink(current))
            if generation:
                package, version = "Cockos", generation[1]
    args = [name, ident, package, *libraries(program), *re.split(r"[ ,]+", depends)]
    args.extend(k + "=" + v for k, v in entry.items() if k.startswith(("x-flatpak", "x-appimage-")))
    if program:
        args.append(str(program))
        if any((program.parent / f"resources/{p}").is_file() for p in ("app.asar", "app/node_modules.asar")):
            args.append("app.asar")
    args.extend(word for word in shlex.split(entry.get("Exec", "")) if word.endswith((".jar", ".exe")))
    family, _, route, reason = next(rule for rule in PROFILES if any(re.search(rule[1], x, re.I) for x in args))
    if reaper:
        family, route = "REAPER / SWELL", "dbusmenu"
        reason = ("The REAPER extension can export the main menu. Local controls stay available "
                  "until Cutefish confirms the window. Command execution is unverified.")
    aliases = [name]
    if program and not local:
        with contextlib.suppress(OSError, RuntimeError):
            aliases.append(program.resolve().name)
    if family == "LibreOffice":
        aliases.append("soffice.bin")
    binary = stamp(program) if program else []
    since = max([0] + [max(s[2:]) for s in (binary, fingerprint[0]) if s])
    if old and (old.get("fingerprint") != fingerprint or old.get("binary") != binary):
        since = max(since, time.time_ns())
    elif old:
        since = max(since, old.get("since", 0))
    return dict(id=ident, name=entry.get("Name", ident[:-8]), package=package, version=version,
                toolkit=family, route=route, reason=reason, aliases=sorted({key(x) for x in aliases if x}),
                command=name, executable=str(program or ""), binary=binary, fingerprint=fingerprint, since=since)


def inventory(cache, force=False):
    generation = stamp(DPKG) + stamp(Path("/var/cache/luminux-menus.changed"))
    matches = cache.get("profile") == PROFILE_VERSION
    valid = matches and cache.get("dpkg") == generation and isinstance(cache.get("owners"), dict)
    previous = {app["id"]: app for app in cache.get("inventory", [])} if matches else {}
    if not valid or force:
        try:
            cache["owners"] = packages()
            cache["dpkg"] = generation
        except (OSError, subprocess.SubprocessError):
            # APT may still be replacing the database. Retry on the next event.
            cache["owners"] = {}
            cache["dpkg"] = None
    seen, apps = set(), []
    for root in directories():
        # Desktop IDs use a dash for subdirectories (e.g. Wine prefixes).
        # Stay in XDG application directories and never recurse into symlinks.
        for path in sorted(root.rglob("*.desktop")):
            ident = "-".join(path.relative_to(root).parts)
            if not ID.fullmatch(ident) or ident in seen:
                continue
            seen.add(ident)
            try:
                app = discover(path, ident, cache["owners"].get(str(path)),
                               previous.get(ident, {}), force)
                if app:
                    apps.append(app)
            except (configparser.Error, KeyError, ValueError, OSError, UnicodeError):
                continue
    return sorted(apps, key=lambda a: (a["name"].casefold(), a["id"]))


def observations():
    events = {}
    for path in RUNTIME.glob("*.event"):
        match = re.fullmatch(r"([0-9a-f]{64})-\d+-\d+\.event", path.name)
        if not match:
            continue
        with contextlib.suppress(OSError, UnicodeError):
            if path.is_file() and path.stat().st_size < 64:
                events.setdefault(match[1], []).append((path.stat().st_mtime_ns, path.read_text()))
    return events


def describe(app, automatic, enabled, events, shared=()):
    route = app["route"]
    reason = app["reason"]
    status = NATIVE if route == "main-menu-v1" else UNSUPPORTED
    if route == "main-menu-v1":
        pass
    elif not automatic or not enabled:
        reason = "Adaptation off. Reopen the application to use its own interface."
    elif route == "gtk3" and not MODULE.is_file():
        status, reason = FAILED, "The GTK 3 module is missing from this session."
    elif route in ("gtk3", "vcl", "gmenu", "dbusmenu"):
        status = PARTIAL
    if automatic and enabled and route == "craft-menu":
        name = re.fullmatch(r"ai\.storyteller\.([a-z]+craft)\.desktop", app["id"])
        if name and os.getenv("LUMINUX_CATALOG_INSTALL") != "1":
            reason = "Automatic editor downloads require a trusted Cutefish desktop. Using publisher menus."
        elif name:
            path = Path.home() / ".local/share/luminux/artcraft" / name[1] / "progress.json"
            with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
                if path.is_file() and path.stat().st_size < 2048:
                    message = json.loads(path.read_text())["message"]
                    if isinstance(message, str) and len(message) < 250:
                        reason = message
                        if "retry" in message:
                            status = FAILED
                        elif "publisher menus" not in message:
                            status = PARTIAL
    if automatic and enabled and route != "main-menu-v1":
        reaper = app["toolkit"] == "REAPER / SWELL"
        # A GTK file chooser in SWELL cannot attest to a REAPER command.
        observed = [event for name in app["aliases"] if name not in shared
                    for event in events.get(name, ()) if event[0] >= app["since"]
                    and (not reaper or event[1].startswith("reaper-"))]
        if not observed and any(name in shared and events.get(name) for name in app["aliases"]):
            status, reason = PARTIAL, "Multiple launchers use this process. Cannot attribute actions to this launcher."
        if observed:
            state = max(observed)[1]
            if reaper:
                if state == "reaper-hidden":
                    reason = "Cutefish imported the REAPER main menu and the local bar is hidden."
                elif state == "reaper-activated":
                    reason = "A global menu selection was sent to REAPER. The result is unverified."
                elif state in ("reaper-unsupported-host", "reaper-unsupported-frame",
                               "reaper-unsupported-menu", "reaper-restored"):
                    status = FAILED
                    reason = {
                        "reaper-unsupported-host": "REAPER does not expose the required SWELL APIs.",
                        "reaper-unsupported-frame": "This REAPER window layout cannot hide its local menu safely.",
                        "reaper-unsupported-menu": "REAPER changed the menu during export or supplied unsupported items.",
                        "reaper-restored": "Cutefish lost the REAPER menu. The local bar was restored.",
                    }[state]
                else:
                    reason = "Waiting for Cutefish to confirm the REAPER main menu."
            elif route == "craft-menu":
                # Child processes can export GTK or Qt dialogs. Only the
                # editor itself can confirm its private Wayland menu.
                if state == "craft-exported":
                    status, reason = PARTIAL, "The matching editor sent a menu to Cutefish. Command delivery is unverified."
                elif state == "craft-activated":
                    status, reason = PARTIAL, "The editor received a menu selection. Its result is unverified."
                elif state == "craft-failed":
                    status, reason = FAILED, "The editor could not maintain its Wayland menu. Local controls are retained."
            elif state == "qt-imported":
                status, reason = PARTIAL, ("Qt associated this window with its DBusMenu. "
                                           "Command execution is unverified.")
            elif state in ("qt-timeout", "qt-withdrawn"):
                status = FAILED
                reason = ("Cutefish did not confirm this Qt window." if state == "qt-timeout" else
                          "The confirmed Qt menu became unavailable.")
                reason += " Qt was asked to restore the local menu."
            elif state in ("timeout", "failed", "withdrawn"):
                status = FAILED
                reason = {"failed": "Could not export the menu or action group.",
                          "timeout": "Cutefish did not confirm every menu action.",
                          "withdrawn": "The exporter lost its connection or the menu became incomplete."}[state]
                reason += " The local menu is retained."
            elif state == "activated":
                status, reason = FULL, ("Last verified GTK window exported its actions, hid its local menu "
                                        "and dispatched a command from Cutefish.")
            elif state == "imported":
                status, reason = PARTIAL, "Cutefish validated this window’s menu and actions. Command execution is unverified."
            elif state == "exporting":
                status, reason = PARTIAL, "Waiting for Cutefish to confirm the exported actions."
    row = {k: app[k] for k in ("id", "name", "toolkit", "package", "version", "route")}
    return dict(row, enabled=enabled, status=status, reason=reason)


def preferences():
    pref = load(CONFIG)
    if CONFIG.exists() and (not pref or not isinstance(pref.get("disabled"), list) or
                            type(pref.get("automatic")) is not bool):
        # Never silently re-enable an application after a preferences error.
        return dict(schema=SCHEMA, automatic=False, disabled=[])
    return dict(schema=SCHEMA, automatic=pref.get("automatic", True) is True,
                disabled=[x for x in pref.get("disabled", []) if isinstance(x, str) and ID.fullmatch(x)])


def session_policy(pref, apps):
    off = set(pref["disabled"])
    denied = {alias for a in apps if a["id"] in off for alias in a["aliases"]}
    data = "[menus]\nautomatic=" + str(pref["automatic"]).lower() + "\n[disabled]\n"
    write(RUNTIME / "policy", data + "".join(x + "=true\n" for x in sorted(denied)))


def startup_choices(pref, cache):
    # Settings belong to the account. Clearing the cache or changing the
    # profile format must not briefly enable an opted-out application.
    # Only parse disabled entries here. Leave the dpkg scan to the worker.
    off = set(pref["disabled"])
    if not pref["automatic"] or not off:
        return []
    old = {row["id"]: row for row in cache.get("inventory", []) if row["id"] in off}
    apps = []
    for root in directories():
        if not off:
            break
        for path in sorted(root.rglob("*.desktop")):
            ident = "-".join(path.relative_to(root).parts)
            if ident not in off:
                continue
            off.remove(ident)
            try:
                app = discover(path, ident, cache.get("owners", {}).get(str(path)),
                               old.get(ident, {}), force=True)
            except (configparser.Error, KeyError, ValueError, OSError, UnicodeError):
                app = None
            if app:
                apps.append(app)
    return apps


def run(command, value=None):
    pref = preferences()
    if command == "allowed":
        return int(not pref["automatic"] or value in pref["disabled"])
    cache = cached_inventory()
    if command == "prepare":
        # The private directory is normally new on each session. Never
        # carry a prior compositor's runtime evidence through a restart.
        for path in RUNTIME.glob("*.event"):
            if re.fullmatch(r"[0-9a-f]{64}-[0-9]+-[0-9]+\.event", path.name):
                with contextlib.suppress(OSError):
                    path.unlink()
        session_policy(pref, startup_choices(pref, cache))
        return 0
    if command not in ("automatic", "enable", "disable", "restore", "sync", "list", "rows", "reapply"):
        return 64
    apps = inventory(cache, command == "reapply")
    if command in ("enable", "disable"):
        if value not in {app["id"] for app in apps}:
            return 64
        off = set(pref["disabled"])
        (off.add if command == "disable" else off.discard)(value)
        pref["disabled"] = sorted(off)
    elif command == "automatic":
        if value not in ("on", "off"):
            return 64
        pref["automatic"] = value == "on"
    elif command == "restore":
        pref.update(automatic=False, disabled=[])
    if command in ("enable", "disable", "automatic", "restore"):
        write(CONFIG, pref)
    session_policy(pref, apps)
    controls = Path(__file__).with_name("electron_controls.py")
    if command not in ("list", "rows") and controls.is_file() and os.getenv("LUMINUX_CATALOG_INSTALL") == "1":
        with contextlib.suppress(OSError, ValueError):
            runpy.run_path(str(controls))["sync"](apps, pref)
    worker = Path(__file__).with_name("artcraft_delivery.py")
    if (command in ("sync", "reapply", "enable", "automatic")
            and os.environ.get("LUMINUX_CATALOG_INSTALL") == "1" and worker.is_file()
            and ((pref["automatic"] and any(a["route"] == "craft-menu" for a in apps))
                 or (Path.home() / ".local/share/luminux/artcraft").is_dir())):
        # Drop the inventory lock before downloading. The background
        # worker coalesces concurrent package and launcher notifications.
        args = ["/usr/bin/python3", "-I", str(worker)]
        if command == "reapply":
            args.append("--refresh")
        with contextlib.suppress(OSError):
            subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    events = observations()
    aliases, shared = set(), set()
    for app in apps:
        shared.update(aliases.intersection(app["aliases"]))
        aliases.update(app["aliases"])
    rows = [describe(a, pref["automatic"], a["id"] not in pref["disabled"], events, shared) for a in apps]
    result = dict(schema=SCHEMA, profile=PROFILE_VERSION, automatic=pref["automatic"], apps=rows)
    write(CACHE, dict(result, inventory=apps, owners=cache["owners"], dpkg=cache["dpkg"]))
    if command == "list":
        print(json.dumps(result))
    elif command == "rows":
        print(int(pref["automatic"]))
        for row in rows:
            print("\t".join(" ".join(str(x).split()) if i else x for i, x in enumerate((
                row["id"], row["name"], row["status"], row["reason"], int(row["enabled"]),
                row["toolkit"], row["version"], row["package"]))))
    return 0


def main(argv):
    if (os.geteuid() == 0 or os.getenv("WAYLAND_DISPLAY") != "cutefish-0" or
            len(argv) not in (1, 2)):
        return 64
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (RUNTIME / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return run(*argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
