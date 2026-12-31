# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux amd64 support in the persistent guest, independent of Hangover.

Like Asahi's muvm, register the interpreter in the guest only. Debian
Multi-Arch supplies a merged root with native ARM64 package management and
the real amd64 ELF loader and libraries. No rootfs overlay or Home mounts
are needed by the interpreter. Only add an amd64 package when APT can
co-install it without removing or replacing native packages.
"""
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import urllib.request

# FEX-Emu/FEX 89de358992ff7d14a789010f320d067866d9697d (MIT), FEX-2612.1.
# SHA-256 from the FEX project's Noble arm64 Packages.gz, authenticated by
# InRelease (Launchpad PPA key EDB98BFE8A2310DC9C4A376E76DBFEBEA206F5AC).
# The Launchpad build URL survives normal PPA index rotation. Do not enroll
# Ubuntu sources in Debian or run the PPA's maintainer scripts.
BUILD = "2612.1-1~n"
DEB = f"fex-emu-armv8.0_{BUILD}_arm64.deb"
URLS = ("https://launchpadlibrarian.net/888718980/" + DEB,
        "https://ppa.launchpadcontent.net/fex-emu/fex/ubuntu/pool/main/f/fex-emu-armv8.0/" + DEB)
SIZE = 3388554
DIGEST = "30c2d1e2a3e22937b7003a002761c8c786a4b0d1069f12f4b3d7af9d2292b487"
BINARIES = {
    "FEX": "805a2385fd7ef87935599a0266ddaacb2cbf183155a85423deaecea0f0076a6f",
    "FEXServer": "fe3d6f9713ff72f0920e16b9d112139287cf77c63dee77bda60526afe2676915",
}
RUNTIME = Path("/usr/local/lib/luminux-fex") / BUILD
LOADER = Path("/lib64/ld-linux-x86-64.so.2")
HANDLER = Path("/proc/sys/fs/binfmt_misc/FEX-x86_64")
CONF = Path("/etc/binfmt.d/luminux-fex.conf")
# Match little-endian x86-64 ET_EXEC and ET_DYN, preserving argv[0] and
# passing the executable fd. Deliberately omit the credential ("C") flag.
MAGIC = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x02\x00\x3e\x00"
MASK = bytes.fromhex("fffffffffffefe00000000fffffffffffeffffff")
BASE = ("libc6", "libgcc-s1", "libstdc++6")
SOURCES = ["-o", "Dir::Etc::SourceList=/etc/apt/sources.list.d/debian.sources",
           "-o", "Dir::Etc::SourceParts=-"]
APT = ["apt-get", *SOURCES, "-o", "Acquire::Retries=2", "-o", "Acquire::https::Timeout=60",
       "-o", "APT::Get::AllowUnauthenticated=false", "-o", "Acquire::AllowInsecureRepositories=false"]
USAGE = ("Usage: kvm-fex status | list | run PROGRAM [ARG ...]\n"
         "       sudo /usr/local/sbin/luminux-services fex setup | install PACKAGE | remove PACKAGE")


def rule():
    def escaped(data):
        return "".join(f"\\x{byte:02x}" for byte in data)
    return f":{HANDLER.name}:M:0:{escaped(MAGIC)}:{escaped(MASK)}:{RUNTIME}/FEX:POF\n"


def package(name):
    name = name.removesuffix(":amd64")
    # APT also interprets paths, patterns, versions, release selectors and
    # trailing +/- operations. Only accept a literal Debian package name.
    if not re.fullmatch(r"[a-z0-9][a-z0-9.+-]{1,127}", name) or name.endswith(("+", "-")):
        raise ValueError("Choose one Debian package name, optionally ending in :amd64.")
    return name + ":amd64"


def fetch(destination):
    for url in URLS:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                if not response.geturl().startswith("https://"):
                    raise ValueError("FEX requires HTTPS.")
                data = response.read(SIZE + 1)
            break
        except OSError:
            if url == URLS[-1]:
                raise ValueError("Could not download the pinned FEX build. Check the network and retry.") from None
    if len(data) != SIZE or hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("FEX download failed verification. Nothing was extracted.")
    destination.write_bytes(data)


def verified(folder):
    for name, expected in BINARIES.items():
        path = folder / name
        if not path.is_file() or path.is_symlink() or not os.access(path, os.X_OK):
            return False
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            return False
    return True


def provision():
    if verified(RUNTIME):
        return
    if RUNTIME.exists():
        raise ValueError("The FEX installation failed verification. Check the guest disk before retrying.")
    RUNTIME.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=RUNTIME.parent) as tmp:
        work = Path(tmp)
        fetch(work / DEB)
        sp.run(["dpkg-deb", "--extract", work / DEB, work / "payload"], check=True)
        stage = work / "runtime"
        stage.mkdir(mode=0o755)
        for name in BINARIES:
            shutil.copyfile(work / "payload/usr/bin" / name, stage / name)
            (stage / name).chmod(0o755)
        shutil.copyfile(work / "payload/usr/share/doc/fex-emu-armv8.0/copyright", stage / "copyright")
        if not verified(stage):
            raise ValueError("Unexpected FEX runtime. No interpreter was registered.")
        stage.rename(RUNTIME)


def active():
    if not HANDLER.is_file():
        return False
    lines = HANDLER.read_text().splitlines()
    return all(line in lines for line in ("enabled", f"interpreter {RUNTIME}/FEX",
                                           "flags: POF", "magic " + MAGIC.hex(), "mask " + MASK.hex()))


def register():
    if not (HANDLER.parent / "register").exists():
        sp.run(["systemctl", "start", "proc-sys-fs-binfmt_misc.mount"], check=True)
    if (HANDLER.parent / "qemu-x86_64").exists():
        raise ValueError("A QEMU x86-64 interpreter is already registered in the guest.")
    if HANDLER.exists() and not active():
        raise ValueError("A different FEX handler is already registered. No handlers were replaced.")
    CONF.parent.mkdir(mode=0o755, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CONF.parent) as tmp:
        staged = Path(tmp) / CONF.name
        staged.write_text(rule())
        staged.replace(CONF)
    if not active():
        sp.run(["/usr/lib/systemd/systemd-binfmt", CONF], check=True)
    if not active():
        raise ValueError("The guest kernel did not register the amd64 interpreter.")


def check_candidate(name):
    # apt-get accepts regex fallback for an unknown name containing a dot.
    # Reject virtual packages, aliases and architecture-independent results.
    candidate = sp.check_output(["apt-cache", *SOURCES, "--no-all-versions", "show", name], text=True)
    if (re.findall(r"^Package: (.+)$", candidate, re.M) != [name.removesuffix(":amd64")]
            or re.findall(r"^Architecture: (.+)$", candidate, re.M) != ["amd64"]):
        raise ValueError("Choose a specific package with an amd64 Debian build.")


def validate_plan(plan):
    for line in plan.splitlines():
        if line.startswith(("Remv ", "Purg ")):
            raise ValueError("This package needs to remove existing guest packages.")
        if line.startswith("Inst ") and " [" in line.partition("(")[0] and "[amd64])" not in line:
            raise ValueError("Update native Debian packages in the guest first. No native package was replaced.")


def install(names):
    args = [*APT, "--no-install-recommends", "--no-remove", "install", *names]
    plan = sp.check_output([*args, "--simulate"], text=True)
    validate_plan(plan)
    sp.run([*args, "-y"], check=True)


def installed(name):
    state = sp.run(["dpkg-query", "-W", "-f=${db:Status-Status} ${Architecture} ${Package}", name],
                   stdout=sp.PIPE, stderr=sp.DEVNULL, text=True)
    if state.returncode not in (0, 1):
        state.check_returncode()
    return state.stdout == "installed amd64 " + name.removesuffix(":amd64")


def runtime_ready():
    if not verified(RUNTIME) or not active() or not LOADER.is_file():
        raise ValueError("FEX is not ready. Run sudo /usr/local/sbin/luminux-services fex setup in the guest.")


def probe():
    runtime_ready()
    # This proves that a dynamically installed amd64 loader actually executes.
    # Never start FEXServer under a privileged account or read settings in Home.
    # FEXServer also needs a writable directory for the per-user server lock.
    with tempfile.TemporaryDirectory(dir="/run") as scratch:
        shutil.chown(scratch, user="nobody", group="nogroup")
        result = sp.run(["/usr/bin/setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups",
                         "--no-new-privs", LOADER, "--version"],
                        env={"PATH": "/usr/bin:/bin", "HOME": scratch, "LC_ALL": "C",
                             "XDG_RUNTIME_DIR": scratch}, capture_output=True, timeout=60)
    if result.returncode or b"GLIBC" not in result.stdout:
        raise ValueError("The unprivileged amd64 loader test failed. Check guest RAM and kernel settings.")


def admin(verb, name):
    os.chdir("/")
    os.umask(0o022)
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", LC_ALL="C", HOME="/root",
                      DEBIAN_FRONTEND="noninteractive")
    if verb == "remove":
        if name in [package(n) for n in BASE]:
            raise ValueError("That library is required by the amd64 runtime.")
        if not installed(name):
            raise ValueError("Choose an installed amd64 package to remove.")
        # dpkg refuses removal if it breaks dependencies. Do not cascade.
        sp.run(["dpkg", "--remove", name], check=True)
        if installed(name):
            raise ValueError("The amd64 package is still installed.")
        return
    print("Checking the FEX runtime and Debian package index…", flush=True)
    provision()
    register()
    sp.run(["dpkg", "--add-architecture", "amd64"], check=True)
    sp.run([*APT, "--error-on=any", "update"], check=True)
    if name:
        check_candidate(name)
    install([package(n) for n in BASE])
    probe()
    if name:
        install([name])
        if not installed(name):
            raise ValueError("The amd64 package did not finish configuring.")
    print("FEX " + BUILD + " · amd64 loader verified")


def run(args):
    if os.geteuid() == 0:
        raise ValueError("Run amd64 apps as the desktop user, without sudo.")
    runtime_ready()
    program = shutil.which(args[0])
    if not program or not stat.S_ISREG(os.stat(program).st_mode):
        raise ValueError("Choose an installed executable or an amd64 Linux binary.")
    with open(program, "rb") as stream:
        header = stream.read(len(MAGIC))
    if len(header) != len(MAGIC) or any((b ^ v) & m for b, v, m in zip(header, MAGIC, MASK)):
        raise ValueError("This command expects a 64-bit x86 Linux executable.")
    os.environ["FEX_ROOTFS"] = ""
    os.execv(program, args)


def main(args):
    if (os.uname().machine != "aarch64" or os.sysconf("SC_PAGE_SIZE") != 4096
            or not Path("/run/systemd/system").is_dir()
            or not re.search(r"(?:^| )luminux\.uid=[1-9][0-9]+(?: |$)", Path("/proc/cmdline").read_text())):
        raise ValueError("FEX needs the Luminux system guest with 4 KiB ARM64 pages.")
    if args == ["status"]:
        runtime_ready()
        print("FEX " + BUILD + " · amd64 interpreter registered")
    elif args == ["list"]:
        rows = sp.check_output(["dpkg-query", "-W", "-f=${db:Status-Status} ${Architecture} ${Package} ${Version}\\n"],
                               text=True)
        for row in rows.splitlines():
            if row.startswith("installed amd64 "):
                print(row.removeprefix("installed amd64 "))
    elif len(args) >= 2 and args[0] == "run":
        run(args[1:])
    elif args == ["setup"] or (len(args) == 2 and args[0] in ("install", "remove")):
        name = package(args[1]) if len(args) == 2 else None
        if os.geteuid() != 0:
            raise ValueError(USAGE)
        with open("/run/luminux-fex.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            admin(args[0], name)
    else:
        raise ValueError(USAGE)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, sp.SubprocessError) as exc:
        sys.exit(f"FEX: {exc}")
