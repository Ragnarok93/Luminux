# SPDX-License-Identifier: GPL-3.0-or-later
"""Snapshot one Store release. No host directory is ever mounted in the VM."""
import contextlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
import time

import coding_desktop
import coding_sources
import coding_tools as tools

PROGRAMS = {key: coding_desktop.EXECUTABLES[key]
            for key in ("chatgpt", "claude-desktop", "freebuff-desktop", "antigravity")}
PROGRAMS["codex"] = coding_sources.PACKAGES["codex"][1]
LIMIT = tools.MAX_EXPANDED
FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@contextlib.contextmanager
def _directory(path, parent=None):
    # Pin each component, including the enclosing release. Never resolve
    # a link in Home, even temporarily during a concurrent Store update.
    opened = []
    try:
        for part in path.parts:
            parent = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=parent)
            opened.append(parent)
        yield parent
    finally:
        for fd in reversed(opened):
            os.close(fd)


def _regular(parent, name):
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError()
    stream = os.fdopen(os.open(name, FLAGS, dir_fd=parent), "rb")
    info = os.fstat(stream.fileno())
    if not os.path.samestat(before, info) or info.st_nlink != 1 or info.st_size > LIMIT:
        stream.close()
        raise ValueError()
    return stream


@contextlib.contextmanager
def _release(key):
    if key not in PROGRAMS:
        raise ValueError()
    exe = Path(PROGRAMS[key])
    with _directory(tools.ROOT / key) as folder:
        with _regular(folder, "state.json") as stream:
            doc = json.loads(stream.read(8192))
        if (not isinstance(doc, dict) or doc.get("exe") != str(exe)
                or not coding_sources.STABLE.fullmatch(doc.get("version", ""))
                or not re.fullmatch("release-[a-f0-9]{32}", doc.get("release", ""))
                or not re.fullmatch("[a-f0-9]{128}" if key in ("codex", "freebuff-desktop")
                                    else "[a-f0-9]{64}", doc.get("digest", ""))):
            raise ValueError()
        with _directory(Path(doc["release"]), folder) as root, _directory(exe.parent, root) as app:
            with _regular(root, ".luminux-managed") as marker, _regular(app, exe.name) as program:
                header = program.read(64)
                if (marker.read(64) != key.encode() or len(header) != 64
                        or header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00"
                        or not os.fstat(program.fileno()).st_mode & 0o100):
                    raise ValueError()
            if key != "codex":
                with _directory(Path("resources"), app) as resources, _regular(resources, "app.asar"):
                    pass
            yield app, exe.name


def available():
    apps = {}
    for key in PROGRAMS:
        with contextlib.suppress(OSError, TypeError, ValueError, RecursionError):
            with _release(key):
                apps[key] = tools.TOOLS[key]
    return apps


def _pack(key, stream, deadline):
    count = size = 0
    git = coding_desktop.FREEBUFF_GIT.relative_to("opt/Freebuff")

    def add(folder, name, relative):
        nonlocal count, size
        count += 1
        if (count > 20000 or len(relative.parts) > 80 or len(str(relative)) > 1024
                or name == "chrome-sandbox" or time.monotonic() >= deadline):
            raise ValueError()
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            with _directory(Path(name), folder) as child, os.scandir(child) as entries:
                for entry in entries:
                    add(child, entry.name, relative / entry.name)
            return
        entry = tarfile.TarInfo(str(relative))
        if (stat.S_ISLNK(info.st_mode) and key == "freebuff-desktop" and relative.parent == git
                and re.fullmatch("git-[a-z0-9-]{1,96}", name) and info.st_nlink == 1):
            target = os.readlink(name, dir_fd=folder)
            if target not in ("git", "git-remote-http"):
                raise ValueError()
            with _regular(folder, target):
                entry.type, entry.linkname = tarfile.SYMTYPE, target
                archive.addfile(entry)
            return
        with _regular(folder, name) as src:
            before = os.fstat(src.fileno())
            entry.size = before.st_size
            size += entry.size
            if size > LIMIT:
                raise ValueError()
            tools.space(Path("/tmp"), entry.size + size + 64 * tools.MIB)
            entry.mode = 0o700 if before.st_mode & 0o111 else 0o600
            archive.addfile(entry, src)
            if os.fstat(src.fileno()).st_ctime_ns != before.st_ctime_ns:
                raise ValueError()

    # Capture only packaged program files. Codex gets its own binary alone,
    # never its wrapper, Home, workspace, login cache or neighboring tools.
    with _release(key) as (app, exe), tarfile.open(fileobj=stream, mode="w", copybufsize=524288) as archive:
        if key == "codex":
            add(app, exe, Path(exe))
        else:
            with os.scandir(app) as entries:
                for entry in entries:
                    add(app, entry.name, Path(entry.name))


def build(key, destination):
    if destination.parent.parent != Path("/tmp") or destination.parent.name == "..":
        raise ValueError()
    deadline = time.monotonic() + 180
    try:
        with _directory(destination.parent) as folder:
            info = os.fstat(folder)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PermissionError()
            # Pass only an anonymous, bounded tar and one new output inode
            # to the compressor. Never let it rescan a live app directory.
            with tempfile.TemporaryFile(dir=destination.parent) as stream:
                _pack(key, stream, deadline)
                stream.seek(0)
                flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_RDWR
                fd = os.open(destination.name, flags, 0o600, dir_fd=folder)
                try:
                    subprocess.run(["/usr/bin/mksquashfs", f"/proc/self/fd/{fd}", "-tar", "-noappend",
                                    "-force-uid", "1000", "-force-gid", "1000", "-no-xattrs",
                                    "-processors", "2", "-mem", "96M", "-comp", "gzip",
                                    "-Xcompression-level", "1", "-no-progress", "-exit-on-error"],
                                   stdin=stream, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   pass_fds=(fd,), check=True, timeout=deadline-time.monotonic(),
                                   env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
                    if os.pread(fd, 4, 0) != b"hsqs":
                        raise ValueError()
                except BaseException:
                    if os.path.samestat(os.fstat(fd), os.stat(destination.name, dir_fd=folder, follow_symlinks=False)):
                        os.unlink(destination.name, dir_fd=folder)
                    raise
                finally:
                    os.close(fd)
    except (tools.Problem, subprocess.SubprocessError, TypeError, RecursionError) as exc:
        raise ValueError("Couldn’t prepare the installed app for KVM.") from exc
