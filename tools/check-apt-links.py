"""Run the matrix's PRoot provision command with Android-style hard link denial."""
import ctypes as c
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


def deny_links():
    # Restrict only this CI process and its children. The parent still needs
    # ordinary filesystem semantics for the native chroot and desktop checks.
    sec = c.CDLL("libseccomp.so.2")
    sec.seccomp_init.argtypes = [c.c_uint32]
    sec.seccomp_init.restype = c.c_void_p
    sec.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    sec.seccomp_rule_add.argtypes = [c.c_void_p, c.c_uint32, c.c_int, c.c_uint]
    sec.seccomp_load.argtypes = [c.c_void_p]
    sec.seccomp_release.argtypes = [c.c_void_p]
    sec.seccomp_release.restype = None
    ctx = sec.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError("Could not initialize link denial")
    try:
        for name in (b"linkat", b"link"):
            nr = sec.seccomp_syscall_resolve_name(name)
            if name == b"link" and nr < 0:  # ARM64 only implements linkat.
                continue
            if nr < 0 or sec.seccomp_rule_add(ctx, 0x00050000 | errno.EACCES, nr, 0):
                raise RuntimeError(f"Could not deny {name!r}")
        if sec.seccomp_load(ctx):
            raise RuntimeError("Could not apply link denial")
    finally:
        sec.seccomp_release(ctx)


command, provision = sys.argv[1:-1], sys.argv[-1]
guest = Path(command[command.index("-r") + 1])
dpkg = guest / "var/lib/dpkg"
reproduce = os.environ["PROFILE"] == "debian" and os.environ["DESKTOP"] == "lxqt"
marker = "/usr/bin/luminux-test-diversion"
if reproduce:
    # Ensure the database has a preexisting record whose backup we can check.
    subprocess.run([*command, f"dpkg-divert --local --no-rename --add {marker}"], check=True)
    original = (dpkg / "diversions").read_bytes()

deny_links()
with tempfile.TemporaryDirectory() as temp:
    stage = Path(temp)
    source = stage / "file"
    source.touch()
    try:
        os.link(source, stage / "alias")
    except PermissionError as exc:
        assert exc.errno == errno.EACCES
    else:
        raise AssertionError("Hard links were unexpectedly permitted")
    print("Verified hard link denial during package installation")

    if reproduce:
        # Reproduce the old dpkg-only loader on the *same* filesystem that
        # will later be retried. The maintainer script runs a new executable.
        old = command.copy()
        old[next(i for i, arg in enumerate(old) if arg.endswith(":/tmp"))] = f"{stage}:/tmp"
        subprocess.run([*old, Path("tools/apt.sh").read_text() + "\nrefresh_apt"], check=True)
        shutil.copyfile("luminux-apt.so", stage / "luminux-apt.so")
        wrapper = stage / "luminux-dpkg"
        wrapper.write_text('#!/bin/sh\nexec /lib/ld-linux-aarch64.so.1 --preload '
                           '/tmp/luminux-apt.so /usr/bin/dpkg "$@"\n')
        wrapper.chmod(0o700)
        failure = subprocess.run([*old, "DEBIAN_FRONTEND=noninteractive apt-get "
                                  "-o Dir::Bin::dpkg=/tmp/luminux-dpkg -o Dpkg::Use-Pty=0 "
                                  "-y --no-install-recommends install libreadline8t64 python3"],
                                 text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        print(failure.stdout)
        assert failure.returncode == 100
        assert "dpkg-divert: error:" in failure.stdout
        assert "diversions-old" in failure.stdout and "Permission denied" in failure.stdout
        assert (dpkg / "diversions").read_bytes() == original
        # dpkg stops after the Python libraries, before the python3 metapackage.
        subprocess.run([*old, """dpkg-query -W -f='${Status}' libpython3-stdlib | grep -Fx 'install ok unpacked'"""],
                       check=True)
        print("Reproduced dpkg-divert failure with Python dependencies still unpacked")

if os.environ["DESKTOP"] == "cutefish-native":
    # Debian's udev postinst ignores a failed database update. Check both
    # the real package output and the published database, not just exit 0.
    args = [*command, provision]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        hwdb_error = False
        for line in proc.stdout:
            sys.stdout.buffer.write(line)
            if b"Failed to write database /usr/lib/udev/hwdb.bin" in line:
                hwdb_error = True
        assert proc.wait() == 0, "Cutefish provisioning failed"
        assert not hwdb_error, "udev could not publish the hardware database"
    database = guest / "usr/lib/udev/hwdb.bin"

    def check_hwdb():
        assert database.is_file() and not database.is_symlink()
        with database.open("rb") as source:
            assert source.read(8) == b"KSLPHHRH"  # systemd HWDB_SIG
        return database.stat().st_ino

    # Exercise atomic replacement and the upgrade path for older guests
    # that reported success without creating hwdb.bin. Only this disposable
    # test root is modified, still under the link-denied seccomp policy.
    before = check_hwdb()
    subprocess.run([*command, "LD_PRELOAD=/tmp/luminux-apt.so systemd-hwdb --usr update"], check=True)
    assert check_hwdb() != before
    database.unlink()
    subprocess.run([*command, Path("tools/apt.sh").read_text() + "\nwindows_sync update"], check=True)
    check_hwdb()
    print("Verified udev hardware database creation, atomic replacement and repair with hard links denied")
else:
    subprocess.run([*command, provision], check=True)

if os.environ["DESKTOP"] == "cutefish":
    # Keep the exact signed index from setup, even if a new nightly is
    # published mid-job. Remove the originals before resolving the plan.
    stage = Path(next(arg.removesuffix(":/tmp") for arg in command if arg.endswith(":/tmp")))
    work, = stage.glob("cutefish.????????")
    payloads = {}
    for deb in work.glob("cutefish-*.deb"):
        assert deb.is_file() and not deb.is_symlink()
        payloads[deb.name] = deb.read_bytes()
        deb.unlink()
    names = [name.split("_")[0] for name in payloads]
    assert len(set(names)) == len(names) == 16
    assert {"cutefish-settings", "cutefish-core", "cutefish-system-monitor", "cutefish-video-player"} <= set(names)
    extras = {}
    for deb in (work / "debian").glob("*.deb"):
        assert deb.is_file() and not deb.is_symlink()
        extras[deb.name] = deb.read_bytes()
        deb.unlink()
    assert {name.split("_")[0] for name in extras} == {"featherpad", "qps", "qalculate-qt", "sgt-puzzles"}
    (work / "offline.conf").write_text('Acquire::https::Proxy "http://127.0.0.1:1";\n'
                                       'Acquire::http::Proxy "http://127.0.0.1:1";\n')
    script = Path("tools/apt.sh").read_text() + """
        work=$1
        shift
        cd "$work"
        export APT_CONFIG="$work/offline.conf"
        LUMINUX_APT_CACHE=1
        luminux_cache_round=1
        download_nightly "$@"
        test "$archive_dir" = /tmp
        # APT would accept a same-sized archive without rehashing it.
        one=$(echo "/tmp/${1}_"*.deb)
        printf X | dd of="$one" bs=1 count=1 conv=notrunc status=none
        if nightly_hits_valid "$@"; then exit 1; fi
        work="$work/debian"
        cd "$work"
        download_archives apt-get featherpad qps qalculate-qt sgt-puzzles
        test "$archive_dir" = /tmp
    """
    with subprocess.Popen([*command, script, "sh", f"/tmp/{work.name}", *names]) as proc:
        for number, archives in ((2, payloads), (3, extras)):
            deadline = time.monotonic() + 60
            while not (stage / f"luminux-cache-{number}.go").is_file():
                assert proc.poll() is None and time.monotonic() < deadline, "No archive cache request"
                time.sleep(.05)
            (stage / f"luminux-cache-{number}.working").touch()
            plan = (stage / f"luminux-cache-{number}.plan").read_text()
            entries = re.findall(r"^'https?://[^'\s]+' ([\w.%+~-]+_(?:arm64|all)\.deb) (\d+) SHA256:([a-fA-F0-9]{64})$", plan, re.M)
            assert {name for name, _, _ in entries} == set(archives), plan
            for name, count, sha in entries:
                data = archives[name]
                assert len(data) == int(count) and hashlib.sha256(data).hexdigest() == sha
                (stage / name).write_bytes(data)
            (stage / f"luminux-cache-{number}.ready").touch()
        assert proc.wait(timeout=90) == 0
    print("Verified offline reuse of sixteen Cutefish and four store packages and same-size corruption rejection")

# Use a fresh private /tmp per request and the normal guest helper with
# both distro APT versions. The first request downloads one small package.
# The second can only succeed if APT accepts the verified staged archive.
if os.environ["DESKTOP"] == "lxqt":
    payload = None
    for attempt in range(2):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary)
            request = command.copy()
            request[next(i for i, arg in enumerate(request) if arg.endswith(":/tmp"))] = f"{stage}:/tmp"
            script = Path("tools/apt.sh").read_text() + "\nLUMINUX_APT_CACHE=1\n"
            flags = "-o Acquire::http::Proxy=http://127.0.0.1:1 -o Acquire::https::Proxy=http://127.0.0.1:1" if attempt else ""
            script += f"install_apt --download-only --reinstall --no-install-recommends {flags} passwd"
            with subprocess.Popen([*request, script]) as proc:
                deadline = time.monotonic() + 60
                while not (stage / "luminux-cache-1.go").is_file():
                    assert proc.poll() is None and time.monotonic() < deadline, "No APT cache request"
                    time.sleep(.05)
                plan = (stage / "luminux-cache-1.plan").read_text()
                item = re.search(r"^'https?://[^'\s]+' (passwd_[\w.%+~-]+_arm64\.deb) (\d+) SHA256:([a-fA-F0-9]{64})$", plan, re.M)
                assert item, plan
                name, count, sha = item.groups()
                if attempt:
                    assert len(payload) == int(count) and hashlib.sha256(payload).hexdigest() == sha
                    (stage / name).write_bytes(payload)
                (stage / "luminux-cache-1.ready").touch()
                assert proc.wait(timeout=90) == 0
                payload = (stage / name).read_bytes()
                assert len(payload) == int(count) and hashlib.sha256(payload).hexdigest() == sha
    print("Verified APT SHA-256 planning and offline archive reuse")
subprocess.run([*command, """getent passwd 1000 && getent passwd messagebus && getent passwd pulse"""],
               check=True)
if reproduce:
    subprocess.run([*command, """for package in libpython3-stdlib python3.13 libreadline8t64 lxqt-panel; do
        dpkg-query -W -f='${Status}' "$package" | grep -Fx 'install ok installed'
    done
    apt-get check"""], check=True)
    backup = dpkg / "diversions-old"
    active = dpkg / "diversions"
    assert backup.is_file() and not backup.is_symlink() and not backup.samefile(active)
    for file in (active, backup):
        assert marker in file.read_text().splitlines()
    print("Verified in-place package recovery and independent diversion backup")
    # Shadow must see a live PID in the existing lock and leave it untouched.
    subprocess.run([*command, Path("tools/apt.sh").read_text() + """
        (set -C; echo "$$" > /etc/group.lock)
        trap 'rm -f /etc/group.lock' EXIT
        if setup_account groupadd luminux-busy; then exit 1; fi
        test "$(cat /etc/group.lock)" = "$$"
        if getent group luminux-busy; then exit 1; fi
        echo "Verified a busy group database stays locked"
    """], check=True)
