#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install a pinned Darling pair from Luminux's transfer directory as the desktop user."""
import ctypes
import fcntl
import hashlib
import lzma
import os
from pathlib import Path
import shutil
import signal
import stat
import sys
import tarfile
import tempfile

from darwin_bundle import BundleError, restore_links

BUILD = "cca9d807b4f5b5ecf860038bd1515d0ad8d799b6"
# downloads.darlinghq.org nightly/20261229/darling-20261229-cca9d807b4-SHA256SUMS
ARCHIVES = {
    "host-arm64.tar.xz": (6167404, "ac5e64ade28609e6497cae10169c0741d85f5234c27809b71970b0d04f5c39de"),
    "macho.tar.xz": (349180696, "4ef13a7d0c610100b8236fbc8121c32bbc692256d097f4dc7d6b335d5dce37b5"),
}
SOURCE = Path("/tmp/luminux-darling")
DESTINATION = Path.home() / ".local/opt/luminux-darling"
MARKER = ".luminux-build"
SCRATCH_MARKER = ".luminux-darling-scratch-v1"
IMAGE = Path("libexec/darling")
PROGRAMS = (Path("bin/darling"), Path("bin/darlingserver"), IMAGE / "usr/libexec/darling/mldr")
CORE = IMAGE / "usr/lib/system/libsystem_kernel.dylib"
# The first nonroot run makes another copy in DPREFIX.
FREE_REQUIRED = 5 * 1024**3
MAX_BYTES = 2 * 1024**3
MAX_ITEMS = 80000
INSTALLED_BYTES = 1959176331


class InstallError(Exception):
    pass


def progress(message):
    print(message, flush=True)


def snapshot(source_fd, name, dest):
    # The transfer directory is in /tmp. Only extract from our own unlinked
    # snapshot so a change after verification cannot change what we read.
    size, digest = ARCHIVES[name]
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=source_fd)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise InstallError("Incomplete Darling download. Download both archives again.")
        check = hashlib.sha256()
        remaining = size
        while remaining:
            block = src.read(min(remaining, 1024**2))
            if not block:
                raise InstallError("The Darling transfer was interrupted. Retry the download.")
            check.update(block)
            dest.write(block)
            remaining -= len(block)
        if check.hexdigest() != digest:
            raise InstallError("Darling verification failed. Download both archives again.")
        dest.seek(0)


def guest_link(path, link):
    # Upstream uses macOS absolute paths relative to its virtual root. Express
    # these relative to the same directory *inside* the image, never Linux /.
    if not path.is_relative_to(IMAGE):
        raise InstallError("Unexpected link outside the Darling image.")
    # The nightly SDK Headers link goes up twelve levels from depth eleven.
    # Guest /.. is /, but copying it literally could point outside DPREFIX.
    if link == "../" * 12 + "Developer/Platforms/MacOSX.platform/Developer/SDKs/MacOSX.sdk/usr/include":
        return link.removeprefix("../")
    if not link.startswith("/"):
        return link
    if (".." in link.split("/")
            or not (link.startswith(("/System/", "/Volumes/SystemRoot/"))
                    or link in ("/proc/self/mounts", "/dev/log", "/usr/share/zoneinfo")
                    or (link == "/" and path == IMAGE / "Volumes/DarlingEmulatedDrive"))):
        raise InstallError("Unsafe Darling image link.")
    return os.path.relpath(IMAGE / link[1:], path.parent)


def unpack(stage, archives):
    pending = []
    total = count = previous = 0
    for archive in archives:
        # 3.13 can discard tar headers as it goes. Older Actions runners
        # still have the bounded member count and data_filter backport.
        options = {"stream": True} if sys.version_info >= (3, 13) else {}
        with tarfile.open(fileobj=archive, mode="r:xz", **options) as tar:
            for member in tar:
                count += 1
                total += member.size
                if (count > MAX_ITEMS or member.size < 0 or total > MAX_BYTES
                        or member.size > 192 * 1024**2):
                    raise InstallError("Darling exceeds the installation limits.")
                name = member.name.removeprefix("./")
                if name in (".", "opt", "opt/darling") and member.isdir():
                    continue
                if (not name.startswith("opt/darling/") or "\\" in name
                        or any(p in ("", ".", "..") for p in name.split("/"))
                        or not (member.isfile() or member.isdir() or member.issym())
                        or member.issparse()):
                    raise InstallError("Unsafe Darling archive entry.")
                path = Path(name).relative_to("opt/darling")
                target = stage / path
                if member.issym():
                    member = member.replace(linkname=guest_link(path, member.linkname), deep=False)
                safe = tarfile.data_filter(member.replace(name=str(path), deep=False), stage)
                # Never restore owners, extended metadata or permission bits
                # from tar. In particular the upstream launcher is setuid.
                if safe.isdir():
                    target.mkdir(mode=0o700, exist_ok=True)
                elif safe.issym():
                    pending.append((target, safe.linkname))
                else:
                    with tar.extractfile(member) as src, target.open("xb") as output:
                        shutil.copyfileobj(src, output, 256 * 1024)
                        os.fchmod(output.fileno(), 0o700 if safe.mode & 0o100 else 0o600)
                    percent = min(99, total * 100 // INSTALLED_BYTES)
                    if percent > previous:
                        previous = percent
                        progress(f"Installing Darling… {percent}%")
    progress("Checking Darling framework links…")
    # Reuse Reef's complete graph validation. No archive entries can be
    # written through links, even when the two tarballs share directories.
    restore_links(stage / IMAGE, pending)
    for path in (*PROGRAMS, CORE):
        mode = (stage / path).lstat().st_mode
        if not stat.S_ISREG(mode) or (path in PROGRAMS and not mode & 0o100):
            raise InstallError("The Darling installation is incomplete.")


def publish(stage, target):
    # Plain rename() can silently replace an existing empty directory.
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError:
        raise InstallError("This Linux system cannot safely publish Darling.") from None
    if rename(-100, os.fsencode(stage), -100, os.fsencode(target), 1):  # AT_FDCWD, RENAME_NOREPLACE
        raise OSError(ctypes.get_errno(), "Cannot publish Darling")


def reclaim(parent_fd):
    # Never treat a matching name alone as evidence of ownership. Keep the
    # marker until the large tree is gone, including if recovery is interrupted.
    for name in os.listdir(parent_fd):
        if not name.startswith(".darling-"):
            continue
        try:
            fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=parent_fd)
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            continue
        try:
            info = os.fstat(fd)
            if (info.st_uid != os.fstat(parent_fd).st_uid or info.st_mode & 0o077
                    or set(os.listdir(fd)) != {SCRATCH_MARKER, "runtime"}):
                continue
            marker = os.stat(SCRATCH_MARKER, dir_fd=fd, follow_symlinks=False)
            if (not stat.S_ISREG(marker.st_mode) or marker.st_nlink != 1
                    or marker.st_uid != info.st_uid
                    or not stat.S_ISDIR(os.stat("runtime", dir_fd=fd, follow_symlinks=False).st_mode)):
                continue
            with os.fdopen(os.open(SCRATCH_MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                  dir_fd=fd), "rb") as stream:
                if stream.read(256) != os.fsencode(name):
                    continue
            shutil.rmtree("runtime", dir_fd=fd)
            os.unlink(SCRATCH_MARKER, dir_fd=fd)
            if os.path.samestat(info, os.stat(name, dir_fd=parent_fd, follow_symlinks=False)):
                os.rmdir(name, dir_fd=parent_fd)
        finally:
            os.close(fd)


def install(source=SOURCE):
    if os.getuid() == 0 or os.geteuid() == 0:
        raise InstallError("Install Darling from the regular desktop account.")
    target = DESTINATION
    parent = target.parent
    for folder in (parent.parent, parent):
        folder.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(folder.lstat().st_mode):
            raise InstallError("Use a local, writable installation directory in Home.")
    fd = os.open(parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InstallError("Darling setup is already running. Try again when it finishes.") from None
        if os.path.lexists(target):
            raise InstallError("The Darling installation folder already exists. No files were replaced.")
        reclaim(fd)
        install_locked(source, target)
    finally:
        os.close(fd)


def install_locked(source, target):
    parent = target.parent
    if shutil.disk_usage(parent).free < FREE_REQUIRED:
        raise InstallError("Free at least 5 GiB in Home for Darling and its first launch.")
    with tempfile.TemporaryDirectory(prefix=".darling-", dir=parent) as tmp:
        work = Path(tmp)
        (work / SCRATCH_MARKER).write_bytes(os.fsencode(work.name))
        stage = work / "runtime"
        stage.mkdir(mode=0o700)
        progress("Verifying Darling downloads…")
        with tempfile.TemporaryFile(dir=parent) as host, tempfile.TemporaryFile(dir=parent) as image:
            fd = os.open(source, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
            try:
                snapshot(fd, "host-arm64.tar.xz", host)
                snapshot(fd, "macho.tar.xz", image)
            finally:
                os.close(fd)
            progress("Installing Darling… 0%")
            unpack(stage, (host, image))
        with (stage / MARKER).open("x") as marker:
            marker.write(BUILD + "\n")
        publish(stage, target)
    progress("Darling installed.")


def cancel(signum, frame):
    signal.signal(signum, signal.SIG_IGN)
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, cancel)
    try:
        install()
        return 0
    except InstallError as error:
        print(error, file=sys.stderr)
    except KeyboardInterrupt:
        print("Darling setup cancelled.", file=sys.stderr)
    except (BundleError, tarfile.TarError, EOFError, lzma.LZMAError, ValueError):
        print("Could not validate the Darling archives. Download both files again.", file=sys.stderr)
    except OSError:
        print("Could not install Darling. Check the download, Home permissions and free space.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
