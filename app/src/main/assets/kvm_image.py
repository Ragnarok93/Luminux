# SPDX-License-Identifier: GPL-3.0-or-later
"""Assemble a private, read-only Debian 13 ARM64 browser appliance under PRoot.

Use only APT-authenticated packages, never the installed chroot's /usr, /etc or
Home. No maintainer scripts, mounts, loop devices or Android privileges.
"""
import gzip
import hashlib
import urllib.request
import lzma
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess as sp
import tarfile
import tempfile
import zlib

BASE = Path("/opt/luminux-cutefish/kvm")
ASSETS = Path(__file__).absolute().parent
PACKAGES = """
linux-image-arm64 busybox-static chromium python3 dbus-daemon dbus-bin dbus-session-bus-common
bash dash coreutils grep sed mawk util-linux iproute2 socat ca-certificates
tigervnc-standalone-server x11-xkb-utils x11-utils xkb-data xdotool openbox
fonts-dejavu-core fonts-liberation xfonts-base xterm ncurses-base git curl ripgrep scrot
gsettings-desktop-schemas bubblewrap xdg-utils libglib2.0-bin libasound2t64 libatspi2.0-0t64
libgbm1 libgtk-3-0t64 libnotify4 libnss3 libsecret-1-0 libuuid1 libxss1 libxtst6 libpipewire-0.3-0t64
x11-utils less jq diffutils findutils patch openssh-client
waypipe wayland-utils libegl1 libgles2 libgl1-mesa-dri waffle-utils
python3-pyqt6 qt6-wayland qt6-qpa-plugins libxcb-cursor0
""".split()
# Full guest packages are installed on the ext4 disk by the guest itself.
# Keep the Android-side installer free of maintainer scripts from this image.
SYSTEM = """
systemd-sysv systemd libpam-systemd dbus-user-session dbus dbus-bin sudo kmod udev iproute2
chromium python3 python3-tk xterm tigervnc-standalone-server openbox x11-xkb-utils
x11-utils xfonts-base fonts-dejavu-core fonts-liberation git curl ripgrep jq
waypipe wayland-utils libegl1 libgles2 libgl1-mesa-dri mesa-utils waffle-utils
libsecret-1-0 libnotify4 libxss1 libxtst6 libpipewire-0.3-0t64
ca-certificates gpgv socat xdg-utils xauth procps e2fsprogs less iputils-ping
""".split()
# modprobe --show-depends also brings in the matching 9pnet and netfs
# dependencies. Nothing from the running Android kernel is used here.
DRIVERS = ("virtio_mmio", "virtio_blk", "virtio_net", "virtio_console", "virtio_rng",
           "squashfs", "9pnet_virtio", "9p", "ext4", "virtio_balloon", "virtio_gpu")


def fetch(work):
    for subdir in ("archives/partial", "lists/partial", "empty"):
        (work / subdir).mkdir(parents=True)
    (work / "status").touch()
    key = "arch=arm64 signed-by=/usr/share/keyrings/debian-archive-keyring.gpg"
    (work / "guest.list").write_text(
        f"deb [{key}] https://deb.debian.org/debian trixie main\n"
        f"deb [{key}] https://deb.debian.org/debian-security trixie-security main\n")
    apt = ["apt-get", "-o", f"Dir::Etc::SourceList={work}/guest.list",
           "-o", f"Dir::Etc::SourceParts={work}/empty", "-o", f"Dir::State::status={work}/status",
           "-o", f"Dir::State::lists={work}/lists", "-o", f"Dir::Cache::archives={work}/archives",
           "-o", "Dir::Cache::pkgcache=", "-o", "Dir::Cache::srcpkgcache=",
           "-o", "APT::Get::AllowUnauthenticated=false", "-o", "Acquire::AllowInsecureRepositories=false",
           "-o", "Acquire::Languages=none", "-o", "Acquire::Retries=2", "-o", "APT::Update::Error-Mode=any"]
    sp.run([*apt, "update"], check=True)
    sp.run([*apt, "-y", "--download-only", "--no-install-recommends", "install", *PACKAGES], check=True)
    return sorted((work / "archives").glob("*.deb")), apt


def unpack(packages, root):
    # Defer all links until all regular files have been written. This also
    # avoids fakeroot chown/hardlink emulation during bulk extraction.
    links = {}
    total = 0
    for package in packages:
        if not package.name.endswith(("_arm64.deb", "_all.deb")):
            raise ValueError("Unexpected package architecture")
        with sp.Popen(["dpkg-deb", "--fsys-tarfile", package], stdout=sp.PIPE) as proc:
            with tarfile.open(fileobj=proc.stdout, mode="r|", bufsize=262144) as archive:
                for entry in archive:
                    name = Path(entry.name)
                    if name.is_absolute() or ".." in name.parts:
                        raise ValueError("Invalid package path")
                    if not name.parts or name.parts[0] not in ("etc", "usr", "boot", "lib", "bin", "sbin"):
                        continue
                    if name.parts[0] in ("lib", "bin", "sbin"):
                        if len(name.parts) == 1:
                            continue
                        name = "usr" / name
                    path = root / name
                    if entry.isdir():
                        path.mkdir(exist_ok=True, parents=True)
                    elif entry.issym() or entry.islnk():
                        links[path] = entry.linkname, entry.issym()
                    elif entry.isreg():
                        total += entry.size
                        if total > 2600 * 1024**2:
                            raise ValueError("Guest exceeds extraction limit")
                        path.parent.mkdir(exist_ok=True, parents=True)
                        with path.open("wb") as out:
                            shutil.copyfileobj(archive.extractfile(entry), out, 262144)
                        path.chmod(0o755 if entry.mode & 0o111 else 0o644)
            # Read tar record padding so the producer does not receive SIGPIPE.
            while proc.stdout.read(65536):
                pass
            if proc.wait():
                raise ValueError("Invalid package payload")
    for path, (target, symbolic) in links.items():
        if not symbolic:
            source = Path(target)
            if source.is_absolute() or ".." in source.parts or not (root / source).is_file():
                raise ValueError("Invalid package hardlink")
            shutil.copy(root / source, path)
    for path, (target, symbolic) in sorted(links.items(), reverse=True):
        if symbolic and not path.exists():
            # Normalize absolute symlinks against the new image's root.
            dest = root / target[1:] if target.startswith("/") else path.parent / target
            dest = Path(os.path.normpath(dest))
            if not dest.is_relative_to(root):
                raise ValueError("Out-of-tree package link")
            path.symlink_to(os.path.relpath(dest, path.parent))
    for name in ("bin", "lib", "sbin"):
        (root / name).symlink_to("usr/" + name)


def kernel(root, out):
    image, = (root / "boot").glob("vmlinuz-*")
    data = image.read_bytes()
    if data[4:8] == b"zimg":
        start, size = struct.unpack_from("<II", data, 8)
        data = data[start:start + size]
    if data.startswith(b"\x1f\x8b"):
        data = zlib.decompress(data, 31)
    elif data.startswith(b"\xfd7zXZ"):
        data = lzma.decompress(data)
    elif data.startswith(b"\x28\xb5\x2f\xfd"):
        data = sp.check_output(["zstd", "-dc"], input=data)
    if data[56:60] != b"ARM\x64":
        raise ValueError("ARM64 kernel image required")
    (out / "Image").write_bytes(data)
    return image.name.removeprefix("vmlinuz-")


def ramdisk(root, stage, out, version):
    sp.run(["depmod", "-b", root, version], check=True)
    for name in ("bin", "drivers", "dev", "sys", "proc", "root"):
        (stage / name).mkdir(parents=True)
    shutil.copy(root / "usr/bin/busybox", stage / "bin")
    (stage / "bin/sh").symlink_to("busybox")
    shutil.copyfile(ASSETS / "kvm_init.sh", stage / "start")
    (stage / "init").write_text("#!/bin/sh\nexec /bin/sh /start early\n")
    (stage / "init").chmod(0o755)
    drivers = {}
    for name in DRIVERS:
        lines = sp.check_output(["modprobe", "--show-depends", "-C", "/dev/null",
                                 "-d", root, "-S", version, name], text=True)
        for line in lines.splitlines():
            if line.startswith("insmod "):
                src = Path(line.split()[1]).resolve(strict=True)
                if not src.is_relative_to(root):
                    raise ValueError("Driver from outside the guest")
                drivers[src] = None
    for index, src in enumerate(drivers):
        target = stage / f"drivers/{index:03}.ko"
        unpacker = {".xz": "xz", ".gz": "gzip", ".zst": "zstd"}.get(src.suffix)
        if unpacker:
            with target.open("wb") as stream:
                sp.run([unpacker, "-dc", src], stdout=stream, check=True)
        else:
            shutil.copyfile(src, target)
    names = "".join(f"{p.relative_to(stage)}\n" for p in sorted(stage.rglob("*")))
    archive = sp.check_output(["cpio", "-o", "-H", "newc", "--owner=0:0"], cwd=stage, input=names.encode())
    (out / "initrd.gz").write_bytes(gzip.compress(archive, compresslevel=3, mtime=0))


def configure(root, work, apt):
    shutil.rmtree(root / "boot")
    # Retain the matching Debian modules for the optional full-system boot.
    # They live on the replaceable, read-only guest disk, never in Android.
    seed = root / "opt/seed"
    seed.mkdir(parents=True)
    for asset in ("kvm_t3.py", "kvm_system.sh", "kvm_services.sh", "kvm_graphics.py", "kvm_graphics.sh",
                  "kvm_apps.py", "kvm_bench.py", "kvm_fex.py", "kvm_fex.sh", "kvm_agent.py"):
        shutil.copyfile(ASSETS / asset, seed / asset)
    # The same Debian 13 ARM64 image and pin as the Android catalog.
    url = ("https://raw.githubusercontent.com/debuerreotype/docker-debian-artifacts/"
           "c6456e3451089a15330de6fa33c75d47fa1ef247/trixie/slim/oci/blobs/rootfs.tar.gz")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=90) as response, (seed / "base.tgz").open("xb") as out:
        for block in iter(lambda: response.read(262144), b""):
            if out.tell() + len(block) > 30284291:
                raise ValueError("Unexpected Debian base size")
            digest.update(block)
            out.write(block)
    if digest.hexdigest() != "9ecb652be573c707bd41b8b97f2597c2edd52a5ca421b966f5c8fc8a118ba6ed":
        raise ValueError("Debian base failed integrity check")
    with tarfile.open(seed / "base.tgz") as tar:
        with tar.extractfile("var/lib/dpkg/status") as status:
            (work / "status").write_bytes(status.read())
    # Resolve against the exact base, isolating the second archives directory.
    # Include the resolved archives so first boot works without the network.
    pool = seed / "pool"
    (pool / "partial").mkdir(parents=True)
    sp.run([*apt, "-o", f"Dir::Cache::archives={pool}", "-y", "--download-only",
            "--no-install-recommends", "install", *SYSTEM], check=True)
    if not any(pool.glob("systemd_*.deb")) or not any(pool.glob("chromium_*.deb")):
        raise ValueError("Incomplete system packages")
    for folder in ("opt/app", "usr/local/bin", "dev", "sys", "proc", "run", "home/luminux", "tmp", "var/lib/xkb", "var/tmp",
                   "usr/local/lib", "usr/local/sbin", "etc/ssl/certs"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    for filename, contents in {
        "passwd": "root:x:0:0::/root:/bin/sh\n",
        "group": "root:x:0:\ntty:x:5:\n",
        "hosts": "127.0.0.1 localhost luminux-vm\n::1 localhost\n",
        "nsswitch.conf": "passwd: files\ngroup: files\nhosts: files dns\n",
        "resolv.conf": "nameserver 10.0.2.3\n",
    }.items():
        dest = root / "etc" / filename
        dest.unlink(missing_ok=True)
        dest.write_text(contents)
    machine = root / "etc/machine-id"
    machine.unlink(missing_ok=True)
    machine.symlink_to("../run/machine-id")
    certs = sorted((root / "usr/share/ca-certificates/mozilla").glob("*.crt"))
    if len(certs) < 50:
        raise ValueError("Missing guest CA roots")
    (root / "etc/ssl/certs/ca-certificates.crt").write_bytes(b"\n".join(c.read_bytes() for c in certs))
    init = root / "usr/local/sbin/kvm-init"
    shutil.copyfile(ASSETS / "kvm_init.sh", init)
    init.chmod(0o755)
    shutil.copyfile(ASSETS / "kvm_agent.py", root / "usr/local/lib/kvm_agent.py")
    shutil.copyfile(ASSETS / "coding_chat.py", root / "usr/local/lib/coding_chat.py")
    (root / "usr/local/lib/luminux").mkdir()
    for asset in ("kvm_graphics.sh", "kvm_graphics.py", "kvm_t3.py"):
        shutil.copyfile(ASSETS / asset, root / "usr/local/lib/luminux" / asset)
    # No post-install scripts ran when unpacking the archives. Use the
    # installed Cutefish GLib tool to generate the guest schema cache.
    sp.run(["/usr/lib/aarch64-linux-gnu/glib-2.0/glib-compile-schemas",
            root / "usr/share/glib-2.0/schemas"], check=True)
    for path in ("bin/sh", "usr/bin/python3", "usr/bin/unshare", "usr/bin/Xtigervnc",
                 "usr/lib/chromium/chromium", "lib/ld-linux-aarch64.so.1"):
        if not os.access(root / path, os.X_OK):
            raise ValueError("Guest missing " + path)


def build():
    os.umask(0o022)
    BASE.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(BASE).free < 4 * 1024**3:
        raise SystemExit(102)
    current = BASE / "current"
    prior = os.readlink(current) if current.is_symlink() else ""
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        work = Path(temp)
        root = work / "root"
        root.mkdir()
        out = work / "image"
        out.mkdir()
        packages, apt = fetch(work)
        unpack(packages, root)
        version = kernel(root, out)
        ramdisk(root, work / "early", out, version)
        configure(root, work, apt)
        (out / "packages").write_text("".join(f"{p.name}\n" for p in packages))
        (out / "system-packages").write_text("".join(f"{p.name}\n" for p in sorted((root / "opt/seed/pool").glob("*.deb"))))
        sp.run(["mksquashfs", root, out / "root.sqfs", "-noappend", "-no-progress",
                "-all-root", "-no-xattrs", "-processors", "2", "-mem", "128M",
                "-comp", "gzip", "-Xcompression-level", "2"], check=True)
        (out / "integrated-v1").touch()
        (out / "home-v1").touch()
        (out / "system-v1").touch()
        name = "guest-" + os.urandom(12).hex()
        out.rename(BASE / name)
        (work / "new").symlink_to(name)
        os.replace(work / "new", current)
    if re.fullmatch(r"guest-[0-9a-f]{24}", prior):
        shutil.rmtree(BASE / prior, ignore_errors=True)


if __name__ == "__main__":
    build()
