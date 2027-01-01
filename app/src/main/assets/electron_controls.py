# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish native frames for packaged VS Code-compatible Electron editors.

The main process reads window.titleBarStyle from its default user profile
before extensions start. It has no equivalent command line switch. Add a
single reversible JSONC default only to known products with no user choice.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

PRODUCTS = {"codium": "VSCodium", "codium-insiders": "VSCodium - Insiders",
            "code": "Code", "code-insiders": "Code - Insiders", "code-oss": "Code - OSS"}
SHARE = Path("/usr/share")
LIMIT = 512 * 1024
KEY = "window.titleBarStyle"
FIELD = ' /* Luminux Cutefish */ "window.titleBarStyle": "native"'
# A profile we created can be removed on rollback. Keep a migrated empty
# file distinct, including when it happened to have the same whitespace.
FIRST = FIELD.replace("Cutefish", "Cutefish first run")
NEW = ("{" + FIRST + " }\n").encode()
TOKEN = re.compile(r'"|//[^\r\n]*|/\*[\s\S]*?\*/|[^ \t\r\n]')


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous editor settings")
    return result


def invalid_number(_value):
    raise ValueError("Invalid number in editor settings")


def decode(text):
    """Validate JSON with comments and trailing commas, retaining source offsets."""
    plain = list(text)
    start = prev = None
    pos = int(text.startswith("\ufeff"))
    if pos:
        plain[0] = " "
    while match := TOKEN.search(text, pos):
        pos = match.end()
        token = match[0]
        if token.startswith(("//", "/*")):
            plain[match.start():pos] = " " * len(token)
            continue
        if start is None:
            start = pos
        if token == '"':
            _, pos = json.decoder.scanstring(text, pos)
        elif token in ("}", "]") and prev == ",":
            plain[comma] = " "
        elif token == ",":
            if prev in (None, ",", "{", "[", ":"):
                raise ValueError("Unexpected comma")
            comma = pos - 1
        prev = token
    value = json.loads("".join(plain), object_pairs_hook=unique, parse_constant=invalid_number)
    if not isinstance(value, dict):
        raise ValueError("Expected editor settings object")
    return value, start


def change(raw, enable):
    if raw is None:
        return NEW if enable else None
    if not enable and raw == NEW:
        return None
    text = raw.decode()
    obj, start = decode(text)
    if enable:
        if any(key in obj for key in (KEY, "window", "window.controlsStyle", "window.customTitleBarVisibility")):
            return raw
        text = text[:start] + FIELD + ("," if obj else "") + text[start:]
        obj[KEY] = "native"
    else:
        field = FIRST if text.startswith(FIRST, start) else FIELD
        if not text.startswith(field, start) or obj.get(KEY) != "native":
            return raw
        end = start + len(field)
        text = text[:start] + text[end + int(text.startswith(",", end)):]
        del obj[KEY]
    if decode(text)[0] != obj:
        raise ValueError("Would change unrelated settings")
    return text.encode()


def stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
            or info.st_size > LIMIT or not info.st_mode & stat.S_IWUSR):
        raise ValueError("Not a private editable settings file")
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, stat.S_IMODE(info.st_mode)


def apply(user, enable=True):
    """Ignore linked, active, ambiguous or concurrently changed profiles."""
    path = user / "settings.json"
    lock = user.parent / "SingletonLock"
    try:
        if os.path.lexists(lock):
            return False
        for folder in (user.parent.parent, user.parent, user):
            if enable:
                folder.mkdir(mode=0o700, exist_ok=True)
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                return False
        before = stamp(path)
        raw = None
        if before:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as f:
                raw = f.read(LIMIT + 1)
        updated = change(raw, enable)
        if updated == raw or (updated and len(updated) > LIMIT):
            return False
        if updated is None:
            if stamp(path) != before or os.path.lexists(lock):
                return False
            path.unlink()
            return True
        with tempfile.NamedTemporaryFile(dir=user, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(updated)
                f.flush()
                if before:
                    os.fchmod(f.fileno(), before[-1])
                os.fsync(f.fileno())
                if stamp(path) != before or os.path.lexists(lock):
                    return False
                if before:
                    tmp.replace(path)
                else:
                    # Never replace a profile created concurrently at first launch.
                    # Android can prohibit hard links for app UIDs. Ask the
                    # guest kernel to publish without replacing a new file.
                    import ctypes
                    rename = getattr(ctypes.CDLL(None), "renameat2", None)
                    if not rename or rename(-100, os.fsencode(tmp), -100, os.fsencode(path), 1):
                        return False
            finally:
                tmp.unlink(missing_ok=True)
        return True
    except (OSError, ValueError, RecursionError):
        return False


def sync(apps, pref=None):
    if (os.geteuid() == 0 or os.getenv("LUMINUX_CATALOG_INSTALL") != "1"
            or os.getenv("WAYLAND_DISPLAY") != "cutefish-0"):
        return
    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not config.is_absolute():
        return
    pref = pref or {"automatic": True, "disabled": []}
    for name, profile in PRODUCTS.items():
        folder = SHARE / name
        binary = folder / name
        ids = {a["id"] for a in apps if a["executable"] == str(binary)}
        if not ids or not os.access(binary, os.X_OK):
            continue
        # Neither profile paths nor setting keys come from desktop entries.
        with contextlib.suppress(OSError, ValueError, RecursionError):
            manifest = folder / "resources/app/product.json"
            if not manifest.is_file() or manifest.stat().st_size > 2 * 1024 * 1024:
                continue
            product = json.loads(manifest.read_bytes())
            if (isinstance(product, dict) and product.get("applicationName") == name
                    and product.get("nameShort") == profile):
                apply(config / profile / "User", pref["automatic"] and ids.isdisjoint(pref["disabled"]))
