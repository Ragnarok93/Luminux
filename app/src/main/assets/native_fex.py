#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in direct Linux x86-64 execution as the Cutefish chroot user only."""
import fcntl
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess as sp
import sys
import tarfile
import tempfile

FEX = runpy.run_path(str(Path(__file__).with_name("kvm_fex.py")))
PERSISTENT = Path("/opt/luminux-cutefish")
BASE = (PERSISTENT / "native-fex" if os.access(PERSISTENT, os.W_OK | os.X_OK) else
        Path.home() / ".local/share/luminux-fex")
CURRENT = BASE / ("direct-" + FEX["BUILD"])
PACKAGES = (*FEX["BASE"], "hello")
PATH = "/usr/bin:/bin"
FALLBACK = "For incompatible apps, use FEX in the Linux workspace."


def require_chroot():
    if (not os.getuid() or not os.geteuid() or os.getenv("LUMINUX_KVM") != "1"
            or "LUMINUX_DARLING_PROOT" in os.environ or "PROOT_LOADER" in os.environ
            or os.getenv("LUMINUX_SYSTEM_GUEST")):
        raise ValueError("Open a Cutefish chroot terminal as the desktop user, without sudo.")
    if os.uname().machine != "aarch64" or os.sysconf("SC_PAGE_SIZE") != 4096:
        raise ValueError("Direct translation requires an ARM64 kernel with 4 KiB pages.")
    if not Path("/proc/self/fd").is_dir() or not os.access("/dev/shm", os.W_OK | os.X_OK):
        raise ValueError("This session needs /proc and writable shared memory.")


def apt_plan(work):
    for name in ("lists/partial", "archives/partial", "empty", "logs"):
        (work / name).mkdir(parents=True)
    (work / "status").touch()
    # Load this configuration before apt.conf.d. No host upgrade hooks,
    # repositories, status database, caches, locks or foreign-architecture edits.
    config = work / "apt.conf"
    config.write_text(f'Dir::Etc::Parts "{work}/empty";\nDir::Etc::Main "/dev/null";\n'
                      f'Dir::Etc::PreferencesParts "{work}/empty";\nDir::Etc::Preferences "/dev/null";\n'
                      'APT::Architecture "amd64";\n#clear APT::Architectures;\n'
                      'APT::Architectures { "amd64"; };\n')
    source = work / "debian.list"
    key = "arch=amd64 signed-by=/usr/share/keyrings/debian-archive-keyring.gpg"
    source.write_text(f"deb [{key}] https://deb.debian.org/debian trixie main\n"
                      f"deb [{key}] https://deb.debian.org/debian-security trixie-security main\n")
    apt = ["/usr/bin/apt-get", "-o", f"Dir::Etc::SourceList={source}",
           "-o", f"Dir::Etc::SourceParts={work}/empty", "-o", f"Dir::State={work}",
           "-o", f"Dir::State::status={work}/status", "-o", f"Dir::Cache={work}",
           "-o", f"Dir::Log={work}/logs", "-o", "Dir::Cache::pkgcache=", "-o", "Dir::Cache::srcpkgcache=",
           "-o", "Acquire::Languages=none", "-o", "APT::Get::AllowUnauthenticated=false",
           "-o", "Acquire::AllowInsecureRepositories=false", "-o", "Acquire::Retries=2",
           "-o", "Acquire::https::Timeout=60", "-o", "APT::Update::Error-Mode=any"]
    env = dict(APT_CONFIG=str(config), HOME=str(work), PATH=PATH, LC_ALL="C")
    return env, [apt + ["update"], apt + ["--download-only", "--no-install-recommends", "-y",
                                         "install", *(p + ":amd64" for p in PACKAGES)]]


def extract(archives, root):
    # Only the signed libraries and the smoke-test ELF. No maintainer scripts.
    seen = set()
    remaining = 96 * 1024**2
    root.mkdir()
    for deb in archives.glob("*.deb"):
        name = deb.name.partition("_")[0]
        if not deb.name.endswith("_amd64.deb") or name not in (*PACKAGES, "gcc-14-base") or name in seen:
            raise ValueError("Unexpected package in the private amd64 download.")
        seen.add(name)
        with sp.Popen(["/usr/bin/dpkg-deb", "--fsys-tarfile", deb], stdout=sp.PIPE) as child:
            with tarfile.open(fileobj=child.stdout, mode="r|") as stream:
                for entry in stream:
                    path = Path(entry.name)
                    if path.is_absolute() or ".." in path.parts:
                        raise ValueError("Invalid Debian archive path.")
                    if (path.parts[:2] not in (("usr", "lib"), ("usr", "lib64"))
                            and path != Path("usr/bin/hello") and path.name != "copyright"):
                        continue
                    remaining -= entry.size
                    if remaining < 0:
                        raise ValueError("The private amd64 libraries exceed the expansion limit.")
                    stream.extract(entry, root, filter="data")
            while child.stdout.read(262144):
                pass
            if child.wait():
                raise ValueError("Could not unpack amd64 libraries.")
    if not set(PACKAGES) <= seen:
        raise ValueError("A required amd64 download is missing.")
    for folder in ("bin", "lib", "lib64"):
        (root / folder).symlink_to("usr/" + folder)
    if not (root / "lib64/ld-linux-x86-64.so.2").is_file():
        raise ValueError("Missing Linux x86-64 loader.")


def environment(release):
    # Explicit interpreter invocation. Keep each root's server and lock
    # separate from other installations and from the initial smoke test.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FEX_", "LD_"))}
    token = hashlib.sha256(str(release).encode()).hexdigest()[:16]
    env.update(FEX_ROOTFS=str(release / "root"), FEX_SERVERSOCKETPATH=f"luminux-{os.getuid()}-{token}",
               FEX_APP_DATA_LOCATION=str(release / "data") + "/",
               FEX_APP_CONFIG_LOCATION=str(release / "config") + "/")
    return env


def probe(release):
    if not FEX["verified"](release / "bin"):
        raise ValueError("Run direct FEX setup first. The runtime is missing or failed verification.")
    env = dict(environment(release), LC_ALL="C")
    if release != CURRENT:
        # Never publish the staging server's live lock with the runtime.
        # An immediate second launch uses its own socket and data directory.
        env.update(HOME=str(release.parent), FEX_APP_DATA_LOCATION=str(release.parent / "data") + "/")
    test = sp.run([release / "bin/FEX", release / "root/usr/bin/hello"], env=env,
                  capture_output=True, timeout=45)
    if test.returncode or b"Hello, world!" not in test.stdout.splitlines():
        raise ValueError("Direct translation failed its Debian hello test on this kernel.")


def setup():
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if BASE.is_symlink() or BASE.stat().st_uid != os.getuid():
        raise ValueError("The private FEX folder is unavailable.")
    with os.fdopen(os.open(BASE / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if CURRENT.exists():
            probe(CURRENT)
            return
        if shutil.disk_usage(BASE).free < 256 * 1024**2:
            raise ValueError("Free 256 MiB for the direct FEX setup.")
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            work = Path(tmp)
            stage = work / "direct"
            stage.mkdir()
            print("Downloading and verifying FEX " + FEX["BUILD"] + "…", flush=True)
            FEX["fetch"](work / "fex.deb")
            sp.run(["/usr/bin/dpkg-deb", "--extract", work / "fex.deb", work / "files"], check=True)
            (stage / "bin").mkdir()
            for name in FEX["BINARIES"]:
                shutil.copy(work / "files/usr/bin" / name, stage / "bin")
            shutil.copy(work / "files/usr/share/doc/fex-emu-armv8.0/copyright", stage)
            print("Fetching signed Debian amd64 libraries in a private directory…", flush=True)
            env, steps = apt_plan(work)
            for args in steps:
                sp.run(args, cwd=work, env=env, check=True, timeout=300)
            extract(work / "archives", stage / "root")
            probe(stage)
            stage.rename(CURRENT)


def run(args):
    if not FEX["verified"](CURRENT / "bin"):
        raise ValueError("Run direct FEX setup first.")
    target = Path(args[0]).expanduser().resolve(strict=True)
    if not stat.S_ISREG(target.stat().st_mode) or not os.access(target, os.X_OK):
        raise ValueError("Select a trusted executable Linux file.")
    magic = FEX["MAGIC"]
    with target.open("rb") as stream:
        header = stream.read(len(magic))
    if len(header) != len(magic) or any((b ^ v) & m for b, v, m in zip(header, magic, FEX["MASK"])):
        raise ValueError("Select a 64-bit x86 Linux ELF executable.")
    binary = CURRENT / "bin/FEX"
    os.execve(binary, [str(binary), str(target), *args[1:]], environment(CURRENT))


def main(args):
    require_chroot()
    if args == ["setup"]:
        setup()
    elif args == ["status"]:
        probe(CURRENT)
    elif len(args) >= 2 and args[0] == "run":
        run(args[1:])
        return
    else:
        raise ValueError("Usage: native_fex.py setup | status | run PATH [ARG ...]")
    print("Direct FEX passed Debian hello. Only open trusted x86-64 Linux programs.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, sp.SubprocessError, tarfile.TarError) as exc:
        sys.exit(f"Direct FEX: {exc}\n{FALLBACK}")
