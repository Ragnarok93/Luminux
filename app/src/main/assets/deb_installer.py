# SPDX-License-Identifier: GPL-3.0-or-later
"""Review local Debian archives and independently check the worker's copy."""
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import NamedTuple

MAX_SIZE = 2 * 1024**3
RECEIPTS = Path("/var/lib/luminux-debs")
NAME = re.compile(r"[a-z0-9][a-z0-9+.-]{1,199}")
INBOX = Path("/tmp/luminux-local.deb")


class Review(NamedTuple):
    package: str
    version: str
    architecture: str
    digest: str
    previous: str
    size: int


class Blocked(ValueError):
    pass


def snapshot(source, output, *, worker=False):
    # A rename between the desktop and worker mounts doesn't protect
    # against a writer holding an open file descriptor.
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (worker and info.st_nlink != 1):
            raise ValueError("Choose a regular Debian package file.")
        if not 0 < info.st_size <= MAX_SIZE:
            raise ValueError("Choose a nonempty .deb file up to 2 GiB.")
        if shutil.disk_usage("/tmp").free < info.st_size + 128 * 1024**2:
            raise OSError(errno.ENOSPC, "No space for the package")
        remaining = info.st_size
        digest = hashlib.sha256()
        while remaining:
            chunk = stream.read(min(1024**2, remaining))
            if not chunk:
                raise ValueError("The package changed. Reopen the file.")
            output.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
        if stream.read(1) or os.fstat(fd).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("The package changed. Reopen the file.")
    return digest.hexdigest()


def installed(package):
    result = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Want} ${db:Status-Status} "
                             "${Architecture} ${Version}", package],
                            text=True, capture_output=True, timeout=15)
    if result.returncode == 1:
        return None
    result.check_returncode()
    want, status, arch, version = result.stdout.strip().split()
    if want == "hold":
        raise Blocked("This package is on hold in Debian.")
    if status in ("config-files", "not-installed"):
        return None
    if status != "installed" or arch not in ("arm64", "all"):
        raise Blocked("Resolve the existing installation in Debian before continuing.")
    return arch, version


def inspect(path, digest, *, verify=False):
    try:
        raw = subprocess.check_output(
            ["dpkg-deb", "--show", "--showformat=${Package}\n${Version}\n${Architecture}", path],
            stderr=subprocess.DEVNULL, timeout=30)
        name, version, arch = raw.decode("ascii").splitlines()
        if not NAME.fullmatch(name) or not re.fullmatch(r"[0-9][a-zA-Z0-9.:+~-]{0,199}", version):
            raise ValueError
        subprocess.run(["dpkg", "--validate-version", version], check=True,
                       stderr=subprocess.DEVNULL, timeout=5)
    except (ValueError, subprocess.SubprocessError):
        raise ValueError("This file is not a valid Debian package.") from None
    if arch not in ("arm64", "all"):
        raise ValueError("This package needs a different processor. Choose ARM64 or all.")
    current = installed(name)
    previous = current[1] if current else ""
    if verify:
        if current != (arch, version):
            raise ValueError("Debian did not install the expected version.")
    elif previous:
        if previous == version:
            raise Blocked("This version is already installed.")
        if subprocess.run(["dpkg", "--compare-versions", version, "gt", previous], timeout=5).returncode:
            raise Blocked("A newer version is already installed. Downgrades are disabled.")
    return Review(name, version, arch, digest, previous, path.stat().st_size)


def prepare(path):
    if not path.is_absolute() or path.suffix.lower() != ".deb":
        raise ValueError("Choose a local .deb file.")
    with tempfile.NamedTemporaryFile(dir="/tmp", suffix=".deb", delete=False) as output:
        staged = Path(output.name)
        try:
            digest = snapshot(path, output)
            output.flush()
            return inspect(staged, digest), staged
        except BaseException:
            staged.unlink(missing_ok=True)
            raise


def publish(staged, digest):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid package digest.")
    target = Path(f"/tmp/luminux-deb-{digest}.deb")
    os.replace(staged, target)
    return target


def tracked():
    # Store only package IDs. The version, architecture and installed
    # state come from dpkg, including after an external update.
    if not RECEIPTS.is_dir():
        return {}
    names = {f.name for f in RECEIPTS.iterdir() if NAME.fullmatch(f.name)}
    if not names:
        return {}
    rows = subprocess.check_output(["dpkg-query", "-W", "-f=${Package} ${db:Status-Status} "
                                    "${Architecture} ${Version}\n"], text=True, timeout=15)
    result = {}
    for row in rows.splitlines():
        parts = row.split()
        if len(parts) == 4 and parts[0] in names and parts[1] == "installed" and parts[2] in ("arm64", "all"):
            result[parts[0]] = (parts[2], parts[3])
    return result


def worker(action, digest, path):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError
    if action == "stage":
        with path.open("xb") as output:
            if snapshot(INBOX, output, worker=True) != digest:
                raise ValueError
        INBOX.unlink()
        inspect(path, digest)
    elif action == "verify":
        review = inspect(path, digest, verify=True)
        RECEIPTS.mkdir(mode=0o755, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=RECEIPTS, delete=False) as marker:
            pass
        os.replace(marker.name, RECEIPTS / review.package)
    else:
        raise ValueError


if __name__ == "__main__":
    try:
        worker(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
    except Blocked:
        sys.exit(108)
    except OSError as error:
        sys.exit(102 if error.errno == errno.ENOSPC else 107)
    except (ValueError, subprocess.SubprocessError):
        sys.exit(107)
