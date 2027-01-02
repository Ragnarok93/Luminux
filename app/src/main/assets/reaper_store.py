#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-user REAPER and ReaPertino installs. No vendor installer or root helper."""
import contextlib
import ctypes
import errno
import fcntl
import hashlib
import html
import http.client
import json
import lzma
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request


DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
ROOT = DATA / "luminux-store/reaper"
CURRENT = ROOT / "current"
ICON = CURRENT / "REAPER/Resources/main.png"
DESKTOP = DATA / "applications/reaper.desktop"
RUNTIME = Path("/tmp/luminux-reaper-runtime")
HASH_PAGE = "https://www.reaper.fm/download.php?hashes=1"
# The Linux ReaPack "Look" asset has no scripts, key maps or menu overrides.
# Pin it independently so Cockos updates never replace a user's theme.
PROFILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "REAPER"
THEME = PROFILE / "ColorThemes/ReaPertinoDark13.ReaperThemeZip"
THEME_URL = ("https://github.com/mtunix/reapertino/releases/download/v1.0.7/"
             "reapack-look-Dark13-linux.ReaperThemeZip")
THEME_SHA = "2d7e1b2ca1216dd72b73996f6bbe802f88480a9d08f6a085a001489543e7c010"
MAX_THEME = 8 * 1024 * 1024
# Minimum reviewed release. Never allow an old page to downgrade an installation.
MINIMUM = "7.86"
MINIMUM_SHA = "5b33b51db5dac1f74172b449eb765b9778df4dbdcb164d930a947d8cb3476656"
VERSION = r"[1-9][0-9]?\.[0-9]{1,3}"
DIGEST = r"[0-9a-f]{64}"
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_UNPACKED = 256 * 1024 * 1024
ENTRY = f"""[Desktop Entry]
Type=Application
Name=REAPER
Comment=Record, edit and mix audio and MIDI
Exec=/usr/bin/python3 -I /tmp/reaper_store.py open -- %F
Icon={ICON if str(ICON).isprintable() and chr(92) not in str(ICON) else "audio-x-generic"}
Terminal=false
StartupWMClass=REAPER
Categories=AudioVideo;Audio;Midi;Recorder;
X-Luminux-Reaper=true
""".encode()


class Error(ValueError):
    pass


def number(version):
    major, minor = version.split(".")
    return int(major), int(minor.ljust(3, "0"))


def release(page):
    # Only pair a stable version with its exact Linux ARM64 filename and
    # SHA-256. Never follow download links supplied by the HTML.
    text = html.unescape(re.sub(r"<[^>]*>", " ", page.decode("utf-8", "replace")))
    # The same page links REAPER v4.75 for legacy macOS systems.
    versions = set(re.findall(rf"\bREAPER\s+v({VERSION})\s*-\s*[0-9]+\s*MB\b", text))
    if len(versions) != 1:
        raise Error("Could not identify the stable REAPER release.")
    version, = versions
    filename = f"reaper{version.replace('.', '')}_linux_aarch64.tar.xz"
    hashes = set(re.findall(rf"\bsha256sum\s+{re.escape(filename)}\s+({DIGEST})\b", text))
    if len(hashes) != 1:
        raise Error("Cockos did not publish a unique ARM64 SHA-256 for this release.")
    digest, = hashes
    if number(version) < number(MINIMUM) or (number(version) == number(MINIMUM) and digest != MINIMUM_SHA):
        raise Error("The REAPER download no longer matches the reviewed release.")
    return version, digest, f"https://www.reaper.fm/files/{number(version)[0]}.x/{filename}"


class Redirect(urllib.request.HTTPRedirectHandler):
    hosts = ("www.reaper.fm", "reaper.fm", "dlcf.reaper.fm")

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if url.scheme != "https" or url.netloc not in self.hosts:
            raise Error("Download redirected to an unrecognized location.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ThemeRedirect(Redirect):
    hosts = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")


def fetch(url, output, maximum):
    digest = hashlib.sha256()
    deadline = time.monotonic() + 180
    redirect = ThemeRedirect if url == THEME_URL else Redirect
    with urllib.request.build_opener(redirect).open(url, timeout=25) as response:
        if response.status != 200:
            raise Error("The publisher returned an incomplete download.")
        while block := response.read(128 * 1024):
            maximum -= len(block)
            if maximum < 0 or time.monotonic() > deadline:
                raise Error("The REAPER download exceeded its size or time limit.")
            digest.update(block)
            output.write(block)
    return digest.hexdigest()


def extract(archive, folder):
    # Bound both dictionary memory and total decoded bytes, including padding,
    # extension records and paths. Do not run install-reaper.sh.
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 * 1024 * 1024)
    with tempfile.TemporaryFile(dir=folder) as raw:
        while not decoder.eof:
            chunk = archive.read(128 * 1024) if decoder.needs_input else b""
            if decoder.needs_input and not chunk:
                raise Error("Incomplete REAPER archive.")
            raw.write(decoder.decompress(chunk, max_length=1024 * 1024))
            if raw.tell() > MAX_UNPACKED:
                raise Error("REAPER archive is too large.")
        raw.seek(0)
        with tarfile.open(fileobj=raw, mode="r:") as source:
            for index, item in enumerate(source):
                path = Path(item.name)
                if (index >= 8192 or len(item.name) > 512 or ".." in path.parts or not path.parts
                        or path.parts[0] != "reaper_linux_aarch64" or item.issparse()
                        or not (item.isdir() or item.isfile())):
                    raise Error("Unexpected path or entry in the REAPER archive.")
                if path.parts[1:2] != ("REAPER",):
                    continue
                target = folder.joinpath(*path.parts[1:])
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as dest, source.extractfile(item) as src:
                        shutil.copyfileobj(src, dest)
                    target.chmod(0o700 if item.mode & 0o111 else 0o600)
    for basename in ("reaper", "libSwell.so"):
        binary = folder / "REAPER" / basename
        with binary.open("rb") as stream:
            header = stream.read(20)
        if (header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\0"
                or (basename == "reaper" and not os.access(binary, os.X_OK))):
            raise Error("The REAPER archive does not contain a compatible Linux ARM64 build.")


def directory(path):
    if not path.is_absolute() or ".." in path.parts:
        raise Error("REAPER needs an absolute data directory.")
    for parent in (*reversed(path.parents), path):
        parent.mkdir(mode=0o700, exist_ok=True)
        if parent.is_symlink() or not parent.is_dir():
            raise Error("REAPER needs a regular data directory.")


def read(path):
    with os.fdopen(os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise Error("Unexpected file in the REAPER installation.")
        return stream.read(4096)


def atomic(path, payload):
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        file = Path(temp) / "new"
        file.write_bytes(payload)
        file.replace(path)


def current():
    if not os.path.lexists(CURRENT):
        return "", ""
    if not CURRENT.is_symlink():
        raise Error("Unexpected REAPER installation. Your files have been kept.")
    target = os.readlink(CURRENT)
    match = re.fullmatch(rf"release-({VERSION})-({DIGEST})-[a-f0-9]{{12}}", target)
    if (not match or (ROOT / target).is_symlink()
            or read(CURRENT / ".luminux") != target.encode()
            or not os.access(CURRENT / "REAPER/reaper", os.X_OK)):
        raise Error("Invalid REAPER installation. Your files have been kept.")
    return match.groups()


def last_check():
    try:
        version, timestamp = read(ROOT / "checked").decode().split()
        if re.fullmatch(VERSION, version) and timestamp.isdecimal():
            return version, int(timestamp)
    except (ValueError, OSError):
        pass
    return "", 0


def status():
    version, _ = current()
    latest, checked = last_check()
    return dict(installed_version=version, latest_version=latest, checked=checked,
                auto_update=not (ROOT / "manual").exists())


def tree_digest(folder):
    """Keep old releases if they contain personal files or local changes."""
    digest = hashlib.sha256()
    size = 0
    for index, path in enumerate(sorted(folder.rglob("*"))):
        if path.name == ".contents" and path.parent == folder:
            continue
        if index > 16384 or path.is_symlink():
            raise Error("Unexpected files in REAPER.")
        digest.update(os.fsencode(path.relative_to(folder)) + b"\0")
        if path.is_dir():
            digest.update(b"D")
            continue
        with os.fdopen(os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK), "rb") as src:
            info = os.fstat(src.fileno())
            size += info.st_size
            if not stat.S_ISREG(info.st_mode) or size > MAX_UNPACKED + 1024:
                raise Error("Unexpected files in REAPER.")
            file_digest = hashlib.sha256()
            while block := src.read(128 * 1024):
                file_digest.update(block)
            digest.update(b"F" + file_digest.digest())
    return digest.hexdigest().encode()


def retire(folder):
    with contextlib.suppress(OSError, Error):
        if read(folder / ".contents") == tree_digest(folder):
            shutil.rmtree(folder)


def remove_extension():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    link = config / "REAPER/UserPlugins/reaper_luminux.so"
    managed = ROOT / "reaper_luminux.so"
    with contextlib.suppress(OSError):
        if link.is_symlink() and os.readlink(link) == str(managed):
            link.unlink()
            if not managed.is_symlink():
                managed.unlink(missing_ok=True)


@contextlib.contextmanager
def locked(name, shared=False):
    with os.fdopen(os.open(ROOT / name, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600), "r+b") as lock:
        try:
            fcntl.flock(lock, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Error("Close REAPER or let the current update finish, then retry.") from None
        yield lock


def install_theme():
    # Copy the verified archive as a unit. REAPER reads it directly. A
    # pre-existing theme, including a user's edit, is never overwritten.
    if os.path.lexists(THEME):
        return
    directory(THEME.parent)
    with tempfile.TemporaryDirectory(dir=THEME.parent) as tmp:
        staged = Path(tmp) / THEME.name
        with staged.open("xb") as out:
            if fetch(THEME_URL, out, MAX_THEME) != THEME_SHA:
                raise Error("ReaPertino failed SHA-256 verification. Please retry installation.")
        # Publish atomically without replacing a concurrent edit. Android
        # app UIDs may be unable to create hard links, including in PRoot.
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        if rename(-100, os.fsencode(staged), -100, os.fsencode(THEME), 1):  # RENAME_NOREPLACE
            code = ctypes.get_errno()
            if code != errno.EEXIST:
                raise OSError(code, os.strerror(code), str(THEME))


def first_theme():
    # Verify again once, when seeding a new profile. Never reset a
    # previous choice on upgrade, reinstall or subsequent launches.
    if os.path.lexists(PROFILE / "reaper.ini"):
        return None
    try:
        with os.fdopen(os.open(THEME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            if (stat.S_ISREG(os.fstat(stream.fileno()).st_mode)
                    and hashlib.sha256(stream.read(MAX_THEME + 1)).hexdigest() == THEME_SHA):
                return THEME
    except OSError:
        pass
    return None


def install(version, digest, url):
    # Unique generations keep reinstalls possible even after an interrupted
    # upgrade or when an old tree has been preserved for a user's edits.
    name = f"release-{version}-{digest}-{secrets.token_hex(6)}"
    dest = ROOT / name
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        stage = Path(temp)
        with tempfile.TemporaryFile(dir=ROOT) as archive:
            if fetch(url, archive, MAX_ARCHIVE) != digest:
                raise Error("REAPER download failed Cockos SHA-256 verification.")
            archive.seek(0)
            extract(archive, stage)
        if not CURRENT.is_symlink():
            install_theme()
            atomic(ROOT / "theme-offered", b"")
        (stage / ".luminux").write_text(name)
        (stage / ".contents").write_bytes(tree_digest(stage))
        with locked("lock"):
            stage.rename(dest)
            activate(dest)


def activate(dest):
    # The desktop entry is stable across releases. Switch the entire binary
    # tree with one rename, retaining the previous tree until this succeeds.
    created = False
    try:
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            link = Path(temp) / "current"
            link.symlink_to(dest.name)
            if not os.path.lexists(DESKTOP):
                with DESKTOP.open("xb") as entry:
                    created = True
                    entry.write(ENTRY)
            link.replace(CURRENT)
    except OSError:
        if created:
            DESKTOP.unlink(missing_ok=True)
        shutil.rmtree(dest, ignore_errors=True)
        raise


def open_args(args):
    # The desktop's %F may contain filenames beginning with '-'. Keep the
    # explicit command-line handoff for a running REAPER instance separate.
    files = list(args)
    flags = []
    if files and files[0] == "--":
        files.pop(0)
    elif files and files[0] == "-nonewinst":
        flags.append(files.pop(0))
    return flags + [os.path.abspath(path) if path.startswith("-") else path for path in files]


def manage(action, args=()):
    if os.geteuid() == 0:
        raise Error("Manage REAPER from your desktop account.")
    if action == "status":
        return status()
    if action == "schedule" and not CURRENT.is_symlink():
        return
    directory(ROOT)
    directory(DESKTOP.parent)
    # A daily network check must not stop a launch. Each running REAPER
    # inherits a shared descriptor. Only activation/removal needs it exclusive.
    opening = action == "open"
    with locked("lock" if opening else "transaction", shared=opening) as lock:
        old, old_digest = current()
        old_folder = ROOT / os.readlink(CURRENT) if old else None
        if opening:
            if not old:
                raise Error("Install REAPER from the App Store first.")
            binary = str((CURRENT / "REAPER/reaper").resolve(strict=True))
            command = [binary, *open_args(args)]
            if RUNTIME.is_file():
                os.environ.pop("LUMINUX_REAPER_THEME", None)
                theme = first_theme()
                if theme and str(theme).isprintable():
                    os.environ["LUMINUX_REAPER_THEME"] = str(theme)
                command.insert(0, str(RUNTIME))
            os.set_inheritable(lock.fileno(), True)
            os.execv(command[0], command)
        if action in ("auto-on", "auto-off"):
            if action == "auto-off":
                atomic(ROOT / "manual", b"")
            else:
                (ROOT / "manual").unlink(missing_ok=True)
            return
        if action == "schedule":
            age = time.time() - last_check()[1]
            if not old or (ROOT / "manual").exists():
                return
            # Offer the Look to installations from before theme support,
            # even if their Cockos release was checked earlier today.
            if (os.environ.get("LUMINUX_CATALOG_INSTALL") == "1"
                    and not (ROOT / "theme-offered").exists()):
                try:
                    install_theme()
                    atomic(ROOT / "theme-offered", b"")
                except (OSError, ValueError, http.client.HTTPException) as error:
                    print(f"ReaPertino unavailable: {error}", file=sys.stderr)
            if 0 <= age < 86400:
                return
        if os.path.lexists(DESKTOP) and (not old or read(DESKTOP) != ENTRY):
            raise Error("A different reaper.desktop exists. Your launcher has been kept.")
        if action == "remove":
            if old:
                with locked("lock"):
                    DESKTOP.unlink(missing_ok=True)
                    CURRENT.unlink()
                    remove_extension()
                retire(old_folder)
            return
        if os.environ.get("LUMINUX_CATALOG_INSTALL") != "1":
            raise Error("Install REAPER from the Luminux Cutefish session.")
        if action != "install" and not old:
            raise Error("Install REAPER first.")
        with tempfile.TemporaryFile(dir=ROOT) as page:
            fetch(HASH_PAGE, page, 2 * 1024 * 1024)
            page.seek(0)
            version, digest, url = release(page.read())
        if old and (number(version) < number(old) or (number(version) == number(old) and digest != old_digest)):
            raise Error("Cockos returned an older or changed release. Existing REAPER kept.")
        if action != "check":
            if old_digest != digest:
                install(version, digest, url)
                if old:
                    retire(old_folder)
            elif not DESKTOP.exists():
                with DESKTOP.open("xb") as entry:
                    entry.write(ENTRY)
        if action != "check" or old_digest == digest:
            checked = int(time.time())
        else:
            checked = 0  # A manual check must not defer an available automatic update.
        atomic(ROOT / "checked", f"{version} {checked}".encode())


def main(args):
    action = args[0] if args else ""
    if action not in ("install", "check", "update", "remove", "status", "open", "schedule", "auto-on", "auto-off"):
        return 2
    try:
        result = manage(action, args[1:])
        if result:
            print(json.dumps(result))
    except Error as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, tarfile.TarError, lzma.LZMAError, http.client.HTTPException) as error:
        print(f"REAPER operation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
