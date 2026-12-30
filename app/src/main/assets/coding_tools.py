#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish's user-scoped Linux ARM64 tools. Never run an upstream installer."""
import contextlib
import errno
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import coding_sources

TOOLS = {"t3": "T3 Code", "t3-web": "T3 Code Web", "claude": "Claude Code",
         "codex": "OpenAI Codex", "freebuff": "Freebuff", "opencode": "OpenCode"}
T3 = ("t3", "t3-web")
DATA = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
ROOT = DATA / "luminux-coding"
APPS = DATA / "applications"
SCRIPT = Path(__file__).absolute()
MIB = 1024 * 1024
MAX_DOWNLOAD = 640 * MIB
MAX_EXPANDED = 2048 * MIB
TRUSTED = {"github.com", "api.github.com", "release-assets.githubusercontent.com",
           "objects.githubusercontent.com", "registry.npmjs.org", "codebuff.com",
           "www.codebuff.com", "freebuff.com", "www.freebuff.com"}


class Problem(Exception):
    """Fixed user-facing message. Do not surface URLs, paths or program output."""


class Cancelled(BaseException):
    pass


def is_proot():
    return os.getenv("LUMINUX_PIDS") not in ("private", "shared")


def safe_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in TRUSTED:
        raise Problem("Unexpected download site. Check for a Luminux update.")
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, safe_url(newurl))


def fetch(url):
    request = urllib.request.Request(safe_url(url), headers={"User-Agent": "Luminux-Cutefish-Store/1"})
    response = urllib.request.build_opener(Redirects).open(request, timeout=25)
    if response.status != 200:
        response.close()
        raise Problem("Incomplete response from the publisher. Retry later.")
    return response


def get_json(url):
    with fetch(url) as source:
        data = source.read(4 * MIB + 1)
        if len(data) > 4 * MIB:
            raise Problem("Publisher metadata exceeded the size limit.")
        return json.loads(data)


def manifest(key):
    if key in T3:
        import coding_t3
        return coding_t3.resolve(key, get_json)
    return coding_sources.resolve(key, get_json)


def directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise Problem("The coding tools folder is not a private directory.")
    return path


def read(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            if stat.S_ISREG(info.st_mode) and info.st_size < 8192:
                return f.read(8192).decode()
    except FileNotFoundError:
        return ""
    raise Problem("Unexpected file in the coding tools folder.")


def atomic(path, text, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text.encode())
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def state(key):
    doc = json.loads(read(ROOT / key / "state.json") or "{}")
    if not isinstance(doc, dict):
        raise Problem("Unreadable installation record.")
    if "version" in doc:
        if (not re.fullmatch("release-[0-9a-f]{32}", str(doc.get("release", ""))) or
                not coding_sources.STABLE.fullmatch(str(doc["version"])) or
                not re.fullmatch(r"[A-Za-z0-9_+./-]{1,256}", str(doc.get("exe", ""))) or
                Path(doc["exe"]).is_absolute() or ".." in Path(doc["exe"]).parts):
            raise Problem("Invalid installation record.")
    return doc


def save(key, doc):
    atomic(ROOT / key / "state.json", json.dumps(doc))


@contextlib.contextmanager
def locked(folder):
    fd = os.open(folder / "operation.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def status(key):
    result = dict(version="", latest="", automatic=True, message="", busy=False, progress="", size=0)
    try:
        folder = ROOT / key
        if not folder.is_dir():
            return result
        doc = state(key)
        result.update({k: doc[k] for k in ("version", "latest", "automatic", "message", "size") if k in doc})
        try:
            with locked(folder):
                pass
        except BlockingIOError:
            result.update(busy=True, progress=read(folder / "progress"))
    except (OSError, ValueError, Problem, TypeError):
        result["message"] = "Could not read the installation. Check Home storage."
    return result


def space(folder, needed):
    if shutil.disk_usage(folder).free < needed + 96 * MIB:
        raise Problem(f"Free at least {(needed // MIB) + 96} MiB in Home and retry.")


def download(info, target, report):
    digest = info["digest"]
    if not re.fullmatch(r"(?:[a-f0-9]{64}|[a-f0-9]{128})", digest):
        raise Problem("Missing publisher checksum.")
    hasher = hashlib.sha512() if len(digest) == 128 else hashlib.sha256()
    done = 0
    start = time.monotonic()
    next_tick = 0
    with fetch(info["url"]) as body, target.open("xb") as out:
        size = int(body.headers.get("Content-Length", "0"))
        expected = info.get("size", 0)
        if size < 0 or max(size, expected) > MAX_DOWNLOAD or (size and expected and size != expected):
            raise Problem("Unexpected download size. Check for updates and retry.")
        size = size or expected
        space(target.parent, size + info.get("unpacked_size", 0))
        while block := body.read(256 * 1024):
            done += len(block)
            now = time.monotonic()
            if done > (size or MAX_DOWNLOAD) or now - start > 1800:
                raise Problem("Download exceeded its time or size limit.")
            hasher.update(block)
            out.write(block)
            if now >= next_tick or done == size:
                next_tick = now + 0.5
                report(f"Downloading {done/MIB:.1f} / {size/MIB:.1f} MiB ({100*done//size}%)"
                       if size else f"Downloading {done/MIB:.1f} MiB")
    if (size and done != size) or hasher.hexdigest() != digest:
        raise Problem("Download verification failed. Check for updates and retry.")
    return done


def unpack(archive, destination):
    # No ownership, links, special files, or upstream install hooks.
    expanded = 0
    with tarfile.open(archive, mode="r|gz") as payload:
        for index, item in enumerate(payload):
            path = Path(item.name)
            expanded += item.size
            if (index >= 20000 or expanded > MAX_EXPANDED or item.size < 0 or
                    path.is_absolute() or ".." in path.parts or len(path.parts) > 40 or
                    len(item.name) > 1024 or item.issparse()):
                raise Problem("Invalid archive path or size.")
            if item.isdir():
                continue
            if not item.isreg() or not path.parts:
                raise Problem("Unexpected link or special file in the download.")
            dest = destination / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            space(destination, item.size)
            with payload.extractfile(item) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out, 512 * 1024)
                if out.tell() != item.size:
                    raise Problem("Incomplete download.")
            dest.chmod(0o700 if item.mode & 0o111 else 0o600)


def binary(folder, relative):
    path = folder / relative
    if not path.resolve().is_relative_to(folder.resolve()) or not stat.S_ISREG(path.lstat().st_mode):
        raise Problem("Missing executable in the ARM64 package.")
    with path.open("rb") as f:
        header = f.read(64)
    if len(header) != 64 or header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00":
        raise Problem("This release is not a Linux ARM64 executable.")
    return path


def launcher(key):
    return APPS / f"luminux-coding-{key}.desktop"


def launcher_text(key):
    return ("[Desktop Entry]\nType=Application\n" + f"Name={TOOLS[key]}\n"
            "Categories=Development;\nIcon=applications-development\nTerminal=false\n"
            "TryExec=/tmp/coding_tools.py\n" + f"Exec=/tmp/coding_tools.py open {key}\n")


def publish(key):
    directory(APPS)
    entry = launcher(key)
    if entry.is_symlink() or (entry.exists() and read(entry) != launcher_text(key)):
        raise Problem("A custom desktop shortcut uses this name. Rename it and retry.")
    if not entry.exists():
        atomic(entry, launcher_text(key), 0o700)


def wrappers():
    # Private, per-session commands surface only installed tools on PATH.
    # A user's ~/.local/bin and settings are never overwritten.
    target = directory(Path(os.environ["XDG_RUNTIME_DIR"]) / "coding-bin")
    for key in TOOLS:
        if key == "t3-web":
            continue
        path = target / key
        available = (ROOT / key / "state.json").is_file() and bool(state(key).get("version"))
        if key == "t3":
            available = available or bool(state("t3-web").get("version"))
        if available:
            line = f'#!/bin/sh\nexec /usr/bin/python3 /tmp/coding_tools.py run {key} "$@"\n'
            if read(path) != line:
                atomic(path, line, 0o700)
        else:
            path.unlink(missing_ok=True)


def install(key, info, doc, report):
    folder = ROOT / key
    with tempfile.TemporaryDirectory(prefix="stage-", dir=folder) as tmp:
        archive = Path(tmp) / "download"
        dest = directory(Path(tmp) / "files")
        size = download(info, archive, report)
        report("Verifying and unpacking the Linux ARM64 release…")
        if key in T3:
            import coding_t3
            relative = coding_t3.extract(key, archive, dest, info)
        else:
            unpack(archive, dest)
            relative = info["executable"]
        exe = binary(dest, relative)
        exe.chmod(0o700)
        if not os.access(exe, os.X_OK):
            raise Problem("Home storage does not allow execution. Check the mount and retry.")
        release = "release-" + uuid.uuid4().hex
        atomic(dest / ".luminux-managed", key)
        publish(key)
        dest.rename(folder / release)
        # The receipt is the sole active-version pointer. No in-place patching.
        current = {**doc, "version": info["version"], "digest": info["digest"],
                   "exe": relative, "release": release, "size": size, "message": ""}
        save(key, current)
        doc.update(current)
    wrappers()


def collect(key, active):
    # Retain replaced binaries until the next session, when no process can
    # still be loading their resources. Clean only our own disposable trees.
    folder = ROOT / key
    for child in folder.iterdir():
        if child.is_symlink() or not child.is_dir() or child.name == active:
            continue
        stage = re.fullmatch(r"stage-[a-z0-9_]{8}", child.name)
        old = re.fullmatch("release-[0-9a-f]{32}", child.name) and read(child / ".luminux-managed") == key
        if stage or old:
            shutil.rmtree(child)


def remove(key, doc):
    entry = launcher(key)
    if not entry.is_symlink() and read(entry) == launcher_text(key):
        entry.unlink()
    save(key, {})
    doc.clear()
    wrappers()


def version_tuple(v):
    return tuple(map(int, v.split(".")))


def operate(action, key, progress):
    directory(ROOT)
    folder = directory(ROOT / key)
    with locked(folder):
        doc = state(key)

        def report(message):
            progress(message)
            atomic(folder / "progress", message)

        try:
            if action == "clean":
                collect(key, doc.get("release"))
                if doc.get("version"):
                    publish(key)
                return
            if action == "remove":
                remove(key, doc)
                return
            if action in ("auto-on", "auto-off"):
                if not doc.get("version"):
                    raise Problem("Install the tool first.")
                doc["automatic"] = action == "auto-on"
                save(key, doc)
                return
            now = int(time.time())
            installed = doc.get("version")
            if action == "daily" and (not installed or not doc.get("automatic", True)
                                      or 0 <= now - doc.get("last_auto", 0) < 86400):
                return
            if action == "update" and not installed:
                raise Problem("Install the tool first.")
            report("Checking " + TOOLS[key] + "…")
            info = manifest(key)
            if installed and version_tuple(info["version"]) < version_tuple(installed):
                raise Problem("Publisher returned an older version. Kept the installed release.")
            doc.update(latest=info["version"], message="", size=info.get("size", 0))
            if action != "check" and (action == "install" or installed != info["version"]):
                install(key, info, doc, report)
            if action != "check":
                doc["last_auto"] = now
            save(key, doc)
        except Cancelled:
            raise
        except Exception as exc:
            doc["message"] = describe(exc)
            with contextlib.suppress(OSError):
                save(key, doc)
            raise
        finally:
            (folder / "progress").unlink(missing_ok=True)


def describe(exc):
    if isinstance(exc, Problem):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        return f"Publisher returned HTTP {exc.code}. Retry later."
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)):
        return "Download interrupted. Check the connection and retry."
    if isinstance(exc, BlockingIOError):
        return "Another operation is in progress."
    if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return "Home storage is full. Free space and retry."
    if isinstance(exc, (PermissionError, OSError)):
        return "Check write and execution permissions in Home and retry."
    return "Could not verify the publisher’s ARM64 release. Retry or update Luminux."
