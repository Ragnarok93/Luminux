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

# These IDs also identify existing receipts and desktop shortcuts. Keep them
# stable across the Store category rename.
TOOLS = {"chatgpt": "ChatGPT", "claude-desktop": "Claude Desktop", "antigravity": "Antigravity",
         "freebuff-desktop": "Freebuff Desktop",
         "deepseek": "DeepSeek", "gemini": "Gemini", "grok": "Grok", "perplexity": "Perplexity",
         "t3": "T3 Code", "t3-web": "T3 Code Web", "codex": "OpenAI Codex",
         "opencode-desktop": "OpenCode Desktop", "agy": "Antigravity CLI",
         "claude": "Claude Code", "opencode": "OpenCode", "freebuff": "Freebuff"}
COMPANIONS = {"claude": "claude-desktop", "opencode": "opencode-desktop", "agy": "antigravity",
              "freebuff": "freebuff-desktop"}
T3_AGENTS = ("claude", "opencode", "agy")
DESKTOPS = ("chatgpt", *COMPANIONS.values())
# Shortcut-only providers have no downloadable Linux package.
WEB_APPS = ("deepseek", "gemini", "grok", "perplexity")
CHAT_URLS = {"chatgpt": "https://chatgpt.com/", "claude-desktop": "https://claude.ai/",
             "antigravity": "https://antigravity.google.com/", "freebuff-desktop": "https://freebuff.com/app",
             "deepseek": "https://chat.deepseek.com/",
             "gemini": "https://gemini.google.com/app", "grok": "https://grok.com/",
             "perplexity": "https://www.perplexity.ai/"}
ELECTRON = tuple(key for key in CHAT_URLS if key in DESKTOPS)
AGENTS = (*COMPANIONS, "codex")
T3 = ("t3", "t3-web")
DATA = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
ROOT = DATA / "luminux-coding"
APPS = DATA / "applications"
SCRIPT = Path(__file__).absolute()
RUNTIME = Path("/opt/luminux-cutefish/coding-runtime")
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
    import coding_desktop
    if url == coding_sources.AGY_MANIFEST or coding_sources.AGY_ARCHIVE.fullmatch(url) or coding_desktop.valid_url(url):
        return url
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in TRUSTED:
        raise Problem("Unexpected download site. Check for a Luminux update.")
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, safe_url(newurl))


def fetch(url, method="GET"):
    request = urllib.request.Request(safe_url(url), method=method, headers={"User-Agent": "Luminux-Cutefish-Store/1"})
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


def download_size(info):
    # npm's unpackedSize describes the installed files. Ask for the actual
    # archive length separately. A publisher may not implement HEAD.
    if info.get("size"):
        return info["size"]
    try:
        with fetch(info["url"], method="HEAD") as body:
            length = int(body.headers.get("Content-Length", "0"))
            if 0 < length <= MAX_DOWNLOAD:
                return length
    except (OSError, Problem, ValueError, http.client.HTTPException):
        pass
    return 0


def manifest(key):
    if key in T3:
        import coding_t3
        return coding_t3.resolve(key, get_json)
    if key in ELECTRON:
        import coding_desktop
        return coding_desktop.resolve(key, fetch)
    return coding_sources.resolve(key, get_json)


def directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise Problem("The AI apps folder is not a private directory.")
    return path


def read(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            if stat.S_ISREG(info.st_mode) and info.st_size < 8192:
                return f.read(8192).decode()
    except FileNotFoundError:
        return ""
    raise Problem("Unexpected file in the AI apps folder.")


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
    if (not isinstance(doc, dict) or type(doc.get("size", 0)) is not int or
            not 0 <= doc.get("size", 0) <= MAX_DOWNLOAD or
            type(doc.get("last_auto", 0)) is not int or type(doc.get("automatic", True)) is not bool or
            type(doc.get("shortcut", False)) is not bool or
            not isinstance(doc.get("message", ""), str) or
            ("latest" in doc and (not isinstance(doc["latest"], str) or not coding_sources.STABLE.fullmatch(doc["latest"])))):
        raise Problem("Unreadable installation record.")
    if "version" in doc:
        if (not isinstance(doc["version"], str) or not isinstance(doc.get("exe"), str) or
                not re.fullmatch("release-[0-9a-f]{32}", str(doc.get("release", ""))) or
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
        if key in CHAT_URLS:
            result["shortcut"] = not launcher(key).is_symlink() and read(launcher(key)) == launcher_text(key)
        if key in WEB_APPS:
            result["automatic"] = False
            if result["shortcut"]:
                result["version"] = "web"
            return result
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


def desktop_key(key):
    return "t3" if key == "t3-web" else key


def launcher(key):
    return APPS / f"luminux-coding-{desktop_key(key)}.desktop"


def icon_path(key):
    # These assets are staged with the Store at every desktop start. The
    # desktop files remain valid when users update their tools or the APK.
    icon = {"t3-web": "t3", "agy": "antigravity", "opencode-desktop": "opencode",
            "freebuff-desktop": "freebuff"}.get(key, key)
    return SCRIPT.parent / "coding-icons" / (icon + ".png")


def identify_window(qt, key):
    from PyQt6.QtGui import QIcon
    qt.setDesktopFileName("luminux-coding-" + desktop_key(key))
    qt.setWindowIcon(QIcon(str(icon_path(key))))


def launcher_text(key, *, legacy=False, previous=False):
    # Reproduce the two older generated forms only for exact migration
    # checks. Never replace a launcher that has been customized.
    if not (legacy or previous):
        key = desktop_key(key)
    icon = "applications-development" if legacy else str(icon_path(key))
    classes = {"opencode-desktop": "ai.opencode.desktop", "claude-desktop": "com.anthropic.Claude",
               "antigravity": "antigravity-app", "t3": "t3code", "chatgpt": "ChatGPT",
               "freebuff-desktop": "freebuff"}
    if key in WEB_APPS or (not previous and (key in CHAT_URLS or key in T3)):
        classes[key] = "luminux-coding-" + key
    category = "Network" if key in WEB_APPS or key == "chatgpt" else "Development"
    startup = "" if legacy or key not in classes else f"StartupWMClass={classes[key]}\n"
    return ("[Desktop Entry]\nType=Application\n" + f"Name={TOOLS[key]}\n"
            f"Categories={category};\nIcon={icon}\n{startup}Terminal=false\n"
            "TryExec=/tmp/coding_tools.py\n" + f"Exec=/tmp/coding_tools.py open {key}\n")


def generated_forms(key):
    return (launcher_text(key), launcher_text(key, previous=True), launcher_text(key, legacy=True))


def retire_old_t3_entry():
    old = APPS / "luminux-coding-t3-web.desktop"
    if not old.is_symlink() and read(old) in generated_forms("t3-web")[1:]:
        old.unlink(missing_ok=True)


def publish(key):
    directory(APPS)
    entry = launcher(key)
    expected, *earlier = generated_forms(desktop_key(key))
    if entry.is_symlink():
        raise Problem("A custom desktop shortcut uses this name. Rename it and retry.")
    current = read(entry)
    if current != expected:
        if entry.exists() and current not in earlier:
            raise Problem("A custom desktop shortcut uses this name. Rename it and retry.")
        atomic(entry, expected, 0o700)
    if key in T3:
        retire_old_t3_entry()


def available_tool(key):
    try:
        return bool(state(key).get("version"))
    except (Problem, OSError, ValueError, TypeError):
        return False


def browser_dir():
    return Path(os.environ["XDG_RUNTIME_DIR"]) / "ai-browser"


def prepare_browser():
    # Only managed providers set XDG_CURRENT_DESKTOP=LuminuxAI:… and can
    # resolve the session-local desktop entry. Leave Cutefish defaults alone.
    folder = directory(browser_dir())
    apps = directory(folder / "applications")
    handlers = ("x-scheme-handler/http=luminux-ai-browser.desktop;\n"
                "x-scheme-handler/https=luminux-ai-browser.desktop;\n")
    files = {
        folder / "xdg-open": '#!/bin/sh\nexec /usr/bin/python3 /tmp/coding_tools.py xdg-open "$@"\n',
        folder / "luminuxai-mimeapps.list": "[Default Applications]\n" + handlers,
        apps / "mimeinfo.cache": "[MIME Cache]\n" + handlers,
        apps / "luminux-ai-browser.desktop": (
            "[Desktop Entry]\nType=Application\nName=Cutefish browser\nNoDisplay=true\n"
            "Exec=/tmp/luminux-browser --login %u\nTerminal=false\n"
            "MimeType=x-scheme-handler/http;x-scheme-handler/https;\n"),
    }
    for path, content in files.items():
        if read(path) != content:
            atomic(path, content, 0o700 if path.name == "xdg-open" else 0o600)

    # GIO checks the user's mimeapps.list before *any* XDG_CONFIG_DIRS
    # fallback. Put the provider-specific association in the higher priority
    # desktop-specific slot. Keep XDG_CONFIG_HOME itself intact so apps see
    # their regular profiles. Never replace an existing file or symlink.
    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    if config.is_absolute():
        with contextlib.suppress(OSError, Problem):
            parent = os.open(directory(config), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                name = "luminuxai-mimeapps.list"
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                with os.fdopen(fd, "w", encoding="ascii") as out:
                    out.write(files[folder / name])
            finally:
                os.close(parent)


def browser_environment(env, *, enable):
    # T3 can start a managed CLI, so repeated launches must not accumulate
    # prefixes. Strip all of them before handing a link back to the desktop.
    folder = str(browser_dir())
    for key, prefix, default in (("PATH", folder, os.defpath),
                                 ("XDG_DATA_DIRS", folder, "/usr/local/share:/usr/share"),
                                 ("XDG_CONFIG_DIRS", folder, "/etc/xdg"),
                                 ("XDG_CURRENT_DESKTOP", "LuminuxAI", "")):
        entries = [p for p in (env.get(key) or default).split(":") if p and p != prefix]
        if enable:
            entries.insert(0, prefix)
        env[key] = ":".join(entries)
    if enable:
        env["BROWSER"] = str(browser_dir() / "xdg-open")
    else:
        env.pop("BROWSER", None)


def provider_open(args):
    # The browser launcher validates the host, port and scheme. Never parse
    # or rebuild an authorization URL here: the provider owns the exact bytes.
    if args[:1] == ["--"]:
        args = args[1:]
    if len(args) != 1 or not args[0] or args[0].startswith("-"):
        return 64
    target = args[0]
    if target != target.strip() or any(ord(c) < 32 or ord(c) == 127 for c in target):
        return 64
    # Don't let browser pseudo-URLs, scheme-relative links or malformed
    # HTTP schemes reach the generic opener as file or protocol requests.
    if re.match(r"(?i)(?:javascript:|data:|blob:|about:|//|https?[\\/\s])", target):
        return 64
    env = os.environ.copy()
    browser_environment(env, enable=False)
    if target.lower().startswith(("http:", "https:")):
        cmd = ["/tmp/luminux-browser", "--login", target]
    else:
        # Project files, folders and non-web protocols belong to the guest.
        cmd = ["/usr/bin/xdg-open", target]
    os.execve(cmd[0], cmd, env)


def wrappers():
    # Private, per-session commands surface only installed tools on PATH.
    # A user's ~/.local/bin and settings are never overwritten.
    prepare_browser()
    target = directory(Path(os.environ["XDG_RUNTIME_DIR"]) / "coding-bin")
    for key in TOOLS:
        if key == "t3-web" or key in DESKTOPS or key in WEB_APPS:
            continue
        path = target / key
        available = available_tool(key)
        if key == "t3":
            available = available or available_tool("t3-web")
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
        elif key in DESKTOPS:
            import coding_desktop
            relative = coding_desktop.extract(key, archive, dest, info)
        else:
            unpack(archive, dest)
            relative = info["executable"]
        exe = binary(dest, relative)
        exe.chmod(0o700)
        if not os.access(exe, os.X_OK):
            raise Problem("Home storage does not allow execution. Check the mount and retry.")
        release = "release-" + uuid.uuid4().hex
        atomic(dest / ".luminux-managed", key)
        if doc.get("shortcut", True):
            publish(key)
        try:
            dest.rename(folder / release)
            # The receipt is the sole active-version pointer. No in-place patching.
            current = {**doc, "version": info["version"], "digest": info["digest"],
                       "exe": relative, "release": release, "size": size, "message": ""}
            save(key, current)
            doc.update(current)
        finally:
            if not available_tool(key) and not doc.get("shortcut"):
                unpublish(key)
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


def unpublish(key):
    entry = launcher(key)
    if key in T3:
        if any(available_tool(other) for other in T3 if other != key):
            return
        retire_old_t3_entry()
    if not entry.is_symlink() and read(entry) in generated_forms(desktop_key(key)):
        entry.unlink(missing_ok=True)


def remove(key, doc):
    # Keep an independently added web app when removing its ARM64 build.
    keep = key in ELECTRON and doc.get("shortcut")
    if not keep:
        unpublish(key)
    save(key, {"shortcut": True} if keep else {})
    doc.clear()
    wrappers()


def version_tuple(v):
    return tuple(map(int, v.split(".")))


def operate(action, key, progress, *, measure=False):
    directory(ROOT)
    folder = directory(ROOT / key)
    with locked(folder):
        if key in WEB_APPS:
            if action in ("install", "shortcut"):
                publish(key)
            elif action in ("remove", "unshortcut"):
                unpublish(key)
            else:
                raise Problem("Web shortcuts have no packages to update.")
            return
        doc = state(key)
        if action in ("shortcut", "unshortcut"):
            if key not in ELECTRON:
                raise Problem("Unknown web app.")
            added = action == "shortcut"
            (publish if added else unpublish)(key)
            # The shortcut choice is independent of release updates and is
            # respected even when a package is removed or reinstalled.
            save(key, {**doc, "shortcut": added})
            return

        def report(message):
            progress(message)
            atomic(folder / "progress", message)

        try:
            if action == "clean":
                collect(key, doc.get("release"))
                if doc.get("shortcut", bool(doc.get("version"))):
                    publish(key)
                else:
                    unpublish(key)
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
            size = doc.get("size", 0) if installed == info["version"] else 0
            if measure and not size:
                size = download_size(info)
            doc.update(latest=info["version"], message="", size=info.get("size", size))
            if action != "check":
                doc["last_auto"] = now
                if action == "install" or installed != info["version"]:
                    install(key, info, doc, report)
                    return
            save(key, doc)
        except Cancelled:
            raise
        except Exception as exc:
            # Avoid downloading a large invalid release every hour when
            # the publisher is offline or the available space is insufficient.
            if action == "daily":
                doc["last_auto"] = int(time.time())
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


def needs_dependencies():
    lib = Path("/usr/lib/aarch64-linux-gnu")
    return ((os.environ.get("LUMINUX_PIDS") == "private" and not os.access(RUNTIME / "bwrap", os.X_OK)) or
            any(not os.access("/usr/bin/" + name, os.X_OK)
                for name in ("git", "bwrap", "rg", "xdg-open")) or
            any(not (lib / name).is_file() for name in
                ("libnotify.so.4", "libsecret-1.so.0", "libnss3.so", "libXss.so.1", "libXtst.so.6", "libpipewire-0.3.so.0")))


def environment(key):
    env = os.environ.copy()
    browser_environment(env, enable=True)
    # Keep Qt's relocated libraries for the terminal, but launch providers
    # with the Debian dynamic loader's ordinary search path.
    for var in ("LD_LIBRARY_PATH", "LD_PRELOAD", "ELECTRON_RUN_AS_NODE", "NODE_OPTIONS"):
        env.pop(var, None)
    if key in DESKTOPS or key in T3:
        for var in ("ELECTRON_DISABLE_SANDBOX", "CHROME_DEVEL_SANDBOX", "ELECTRON_NO_ASAR", "NODE_PATH",
                    "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES", "MESA_LOADER_DRIVER_OVERRIDE",
                    "GALLIUM_DRIVER", "LIBGL_ALWAYS_SOFTWARE", "EGL_PLATFORM"):
            env.pop(var, None)
    if key == "opencode-desktop":
        from coding_t3 import client_graphics
        client_graphics(os.environ, env)
    if key in T3 and not os.access("/proc/sys/kernel/random/boot_id", os.R_OK):
        identity = Path("/tmp/coding-runtime/coding-identity.so")
        if identity.is_file():
            env["LD_PRELOAD"] = str(identity)
    # Codex rejects helpers in its writable workspace and temp trees.
    if key == "codex" and env.get("LUMINUX_PIDS") == "private" and os.access(RUNTIME / "bwrap", os.X_OK):
        env["PATH"] = str(RUNTIME) + ":" + env.get("PATH", os.defpath)
    if key in T3 or key in ("agy", "antigravity"):
        env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    if key in T3 or key in ("claude", "claude-desktop"):
        env["DISABLE_AUTOUPDATER"] = "1"
    if key in T3 or key in ("opencode", "opencode-desktop"):
        env["OPENCODE_DISABLE_AUTOUPDATE"] = "1"
    if key == "freebuff-desktop":
        env["FREEBUFF_DISABLE_UPDATE_CHECK"] = "1"
    return env


def executable(key):
    record = state(key)
    if not record.get("version"):
        raise Problem("Install this AI app in the App Store first.")
    return binary(ROOT / key / record["release"], record["exe"])


def run_command(key, args, interactive=False):
    if key == "t3" and available_tool("t3-web"):
        key = "t3-web"
    # Only the default graphical invocation uses the managed browser
    # handoff. Preserve headless servers and every custom CLI option.
    if (key in T3 and (not args or args == ["start"])
            and (os.getenv("WAYLAND_DISPLAY") or os.getenv("DISPLAY"))):
        return desktop(key)
    program = executable(key)
    env = environment(key)
    if key in T3:
        import coding_t3
        cmd = coding_t3.command(key, program)
    else:
        cmd = [str(program)]
    if interactive and key == "codex":
        # Sign-in is independent of filesystem sandbox support. Check a
        # harmless command without ever retrying outside the sandbox.
        try:
            with subprocess.Popen([*cmd, "sandbox", "--", "/bin/pwd"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  stdin=subprocess.DEVNULL, start_new_session=True) as probe:
                try:
                    code = probe.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    # A nested namespace setup can stall under PRoot. Only
                    # stop our own probe group, never the interactive CLI.
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(probe.pid, signal.SIGKILL)
                    code = -1
        except OSError:
            code = -1
        if code:
            print("Codex could not run a sandboxed command. Check bubblewrap and user namespaces. "
                  "If using PRoot, try native chroot. No security settings were changed.", flush=True)
            if sys.stdin.isatty():
                input("Press Enter to continue to Codex…")
    if interactive:
        result = subprocess.call([*cmd, *args], env=env)
        if result and sys.stdin.isatty():
            input(f"{TOOLS[key]} exited with status {result}. Press Enter to close…")
        return result
    os.execvpe(cmd[0], [*cmd, *args], env)


def preferred(key):
    # A web chat cannot operate a managed local CLI. Keep coding agents
    # with a project workspace or in Terminal.
    if key == "opencode" and available_tool("opencode-desktop"):
        return "opencode-desktop"
    if key in T3_AGENTS or key in T3:
        for workspace in ("t3-web", "t3"):
            if available_tool(workspace):
                return workspace
    return key


def browser_ready():
    return os.access("/tmp/luminux-browser", os.X_OK)


def open_web(key):
    if key not in CHAT_URLS:
        raise Problem("Unknown AI destination.")
    if not browser_ready():
        raise Problem("The Cutefish browser launcher is unavailable. Restart the desktop and try again.")
    subprocess.Popen([sys.executable, "/tmp/luminux-browser", "--ai", key],
                     start_new_session=True, cwd=Path.home(), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_compatible(key):
    """Only an explicit request from the desktop package controls can boot a guest."""
    if key not in (*ELECTRON, "codex") or os.getenv("LUMINUX_KVM") != "1":
        raise Problem("App compatibility is unavailable in this session.")
    executable(key)
    import kvm_session
    if not kvm_session.installed():
        raise Problem("Set up App compatibility in the App Store and retry.")
    if not kvm_session.launch("", "codex-gui" if key == "codex" else key):
        raise Problem("Couldn’t open the app. Check App compatibility in the App Store and retry.")


def open_tool(key, *, terminal=False, native=False):
    if not terminal and not native and key in CHAT_URLS:
        if not status(key).get("shortcut") and not available_tool(key):
            raise Problem("Add the web shortcut in the App Store first.")
        return open_web(key)
    if not terminal and key in T3:
        key = preferred(key)
    executable(key)
    if not terminal and key in T3_AGENTS:
        key = preferred(key)
        executable(key)
    if not terminal and (key in T3 or key in DESKTOPS or key == "codex"):
        cmd = [sys.executable, SCRIPT, "desktop", key]
    else:
        terminal_path = "/opt/luminux-cutefish/current/usr/bin/cutefish-terminal"
        if not os.access(terminal_path, os.X_OK):
            raise Problem("Install the Cutefish terminal and retry.")
        cmd = [terminal_path, "-e", "/usr/bin/python3", SCRIPT, "terminal", key]
    subprocess.Popen(cmd, start_new_session=True, cwd=Path.home(), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def native_app(key, program, env):
    import coding_t3
    if key == "opencode-desktop":
        # The official .deb keeps the native app and its own CLI side by side
        # under usr/{bin,share}. Never overlay the system-wide /usr tree.
        resources = program.parent.parent / "share"
        env["XDG_DATA_DIRS"] = str(resources) + ":" + env.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")
        env["OPENCODE_BIN_PATH"] = str(resources / "opencode/opencode-cli")
        with subprocess.Popen([str(program)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as child:
            if child.wait():
                raise Problem("The native desktop client stopped. Check Wayland support and desktop libraries.")
    elif not coding_t3._desktop(program, env):
        raise Problem("The application closed before opening a window.")


def desktop(key):
    import coding_t3
    message = "Check the desktop dependencies and available space in Home."
    try:
        if key in T3:
            server = None
            if key == "t3" and available_tool("t3-web"):
                with contextlib.suppress(Problem, OSError, ValueError):
                    server = executable("t3-web")
            coding_t3.launch(key, executable(key), environment(key), standalone=server)
        elif key == "codex":
            import coding_chat
            coding_chat.launch(executable(key), environment(key))
        elif key in ELECTRON and coding_t3.no_browser_namespaces(os.environ):
            raise Problem("This kernel can’t isolate the desktop package. Open the web app or use "
                          "App compatibility in the app’s details.")
        else:
            native_app(key, executable(key), environment(key))
        return 0
    except (Problem, coding_t3.DesktopUnavailable) as error:
        message = str(error)
    except Exception:
        pass  # Never expose account, project or pairing data.
    from PyQt6.QtWidgets import QApplication, QMessageBox
    qt = QApplication.instance() or QApplication(["luminux-coding"])
    identify_window(qt, key)
    dialog = QMessageBox()
    dialog.setWindowTitle(TOOLS[key])
    dialog.setText(TOOLS[key] + " could not start.")
    companion = next((cli for cli, app in COMPANIONS.items() if app == key), None)
    alternative = {}
    if companion:
        if available_tool(companion):
            workspace = next((app for app in T3 if available_tool(app)), None)
            if companion in T3_AGENTS and workspace:
                message += " Select " + TOOLS[companion] + " in T3 Code’s provider settings."
                alternative[dialog.addButton("Open T3 Code", QMessageBox.ButtonRole.ActionRole)] = workspace
            alternative[dialog.addButton("Terminal", QMessageBox.ButtonRole.ActionRole)] = companion
        elif companion in T3_AGENTS:
            message += " For a local alternative, install " + TOOLS[companion] + " and T3 Code in AI."
    web = None
    if key in CHAT_URLS:
        web = dialog.addButton("Open web app", QMessageBox.ButtonRole.ActionRole)
    dialog.setInformativeText(message)
    dialog.addButton(QMessageBox.StandardButton.Close)
    dialog.exec()
    if web and dialog.clickedButton() == web:
        open_web(key)
        return 0
    chosen = alternative.get(dialog.clickedButton())
    if chosen:
        open_tool(chosen, terminal=chosen in AGENTS)
    return 1


def batch(action):
    errors = 0
    for key in TOOLS:
        if key in WEB_APPS or (action != "check" and not (ROOT / key).is_dir()):
            continue
        if action == "check" and key in (*ELECTRON, "t3") and not available_tool(key):
            continue
        try:
            operate(action, key, print if action == "check" else lambda _: None, measure=action == "check")
        except Exception as exc:
            if action == "check":
                print(f"{TOOLS[key]} · {describe(exc)}")
            errors += 1
    if action == "check":
        print("Some releases could not be checked. See AI for details." if errors
              else "Checked AI apps.")
    return int(bool(errors))


def main(args):
    if os.geteuid() == 0:
        raise Problem("Use your regular Cutefish desktop account.")
    if args[:1] == ["xdg-open"]:
        return provider_open(args[1:])
    if args == ["prepare"]:
        batch("clean")
        wrappers()
        return 0
    if args == ["schedule"]:
        time.sleep(45)
        while True:
            batch("daily")
            time.sleep(3600)
    if args == ["check"]:
        return batch("check")
    if len(args) < 2 or args[1] not in TOOLS:
        return 64
    action, key, *extra = args
    if action == "web" and key in CHAT_URLS and not extra:
        open_web(key)
        return 0
    if action in ("shortcut", "unshortcut") and key in CHAT_URLS and not extra:
        operate(action, key, print)
        print(TOOLS[key] + (" · Shortcut added" if action == "shortcut" else " · Shortcut removed"))
        return 0
    if action == "compatible" and key in (*ELECTRON, "codex") and not extra:
        open_compatible(key)
        return 0
    if action == "native" and key in ELECTRON and not extra:
        open_tool(key, native=True)
        return 0
    if key in WEB_APPS and action not in ("install", "remove", "open"):
        return 64
    if action == "run":
        return run_command(key, extra)
    if extra:
        return 64
    if action == "desktop" and (key in T3 or key in DESKTOPS or key == "codex"):
        return desktop(key)
    if action == "terminal" and key in AGENTS:
        return run_command(key, [], interactive=True)
    if action == "open" or (action == "console" and key in AGENTS):
        open_tool(key, terminal=action == "console")
        if key in WEB_APPS:
            return 0
        print("Starting " + TOOLS[key if action == "console" else desktop_key(preferred(key))] + "…")
        return 0
    if action not in ("check", "install", "update", "auto-on", "auto-off", "remove"):
        return 64
    operate(action, key, print, measure=action == "check")
    if key in WEB_APPS:
        print(TOOLS[key] + (" · Shortcut installed" if action == "install" else " · Shortcut removed"))
        return 0
    print(TOOLS[key] + " · " + {"check": "Checked", "install": "Installed", "update": "Up to date",
          "auto-on": "Daily updates on", "auto-off": "Daily updates off",
          "remove": "Removed. Storage is reclaimed next session."}[action])
    return 0


def cancel(*_):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise Cancelled()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, cancel)
    try:
        sys.exit(main(sys.argv[1:]))
    except (KeyboardInterrupt, Cancelled):
        sys.exit(130)
    except Exception as error:
        print(describe(error))
        sys.exit(1)
