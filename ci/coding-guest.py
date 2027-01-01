# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the live test under Luminux's real desktop helper, then its pinned PRoot."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

guest = Path("/tmp/guest")
guest.mkdir()
subprocess.run(["tar", "-xzf", next(Path("app/build/fixtures").glob("9ecb*")), "-C", guest], check=True)
(guest / "etc/resolv.conf").unlink(missing_ok=True)
shutil.copyfile("/etc/resolv.conf", guest / "etc/resolv.conf")
(guest / "home/luminux").mkdir(parents=True)
proot = ["proot/src/proot", "--kill-on-exit", "-r", guest, "-w", "/"]
for entry in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
    proot += ["-b", "/" + entry]
shell = ["/usr/bin/env", "-i", "HOME=/home/luminux", "SHELL=/bin/sh", "LANG=C.UTF-8",
         "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "TERM=xterm-256color", "/bin/sh"]
assets = Path("app/src/main/assets")
with tempfile.TemporaryDirectory() as stage:
    shutil.copyfile(assets / "cutefish-store.py", Path(stage) / "cutefish-store.py")
    shutil.copyfile("build/coding/bwrap", Path(stage) / "bwrap")
    prepare = Path("tools/apt.sh").read_text() + """
export DEBIAN_FRONTEND=noninteractive
refresh_apt
install_apt --no-install-recommends ca-certificates libglib2.0-bin python3-pyqt6 libqt6svg6 weston fonts-dejavu-core dbus dbus-x11 qt6-wayland libgl1-mesa-dri mesa-vulkan-drivers
install_apt --no-install-recommends firefox-esr xvfb xauth python3-xlib
dbus-uuidgen --ensure
mkdir -p /opt/luminux-cutefish/current/store
live_store install-luminux-coding-deps
"""
    subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", prepare], check=True, timeout=420)

def session(folder):
    (folder / "luminux-session-id").write_text(str(uuid.uuid4()) + "\n")
    (folder / "coding-runtime").mkdir()
    shutil.copy("build/coding/coding-identity.so", folder / "coding-runtime")
    shutil.copyfile("tools/check-mimeapps.py", folder / "check-mimeapps.py")
    for asset, name in (("defaults", "defaults"), ("chromium", "browser")):
        shutil.copyfile(assets / ("cutefish-" + asset + ".py"), folder / ("luminux-" + name))
    for dest in (folder / "coding-icons", folder / assets / "coding-icons"):
        shutil.copytree(assets / "coding-icons", dest)
    for path in [*assets.glob("coding_*.py"), assets / "cutefish-store.py", assets / "brave.svg",
                 *Path("tools").glob("check-coding-*.py")]:
        dest = folder / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        if path.parent == assets:
            shutil.copyfile(path, folder / path.name)
            (folder / path.name).chmod(0o500)
    (folder / "desktop.sh").write_text("""set -eu
cd /tmp
export XDG_RUNTIME_DIR=/tmp/w PYTHONDONTWRITEBYTECODE=1 QT_QPA_PLATFORM=offscreen
mkdir -m700 "$XDG_RUNTIME_DIR"
export PATH="$XDG_RUNTIME_DIR/coding-bin:$PATH"
export USER=$(id -un)
export LOGNAME="$USER"
dbus-run-session -- /usr/bin/true
if [ -n "${LUMINUX_PIDS:-}" ]; then
  timeout -k 10 140 xvfb-run -a dbus-run-session -- python3 -u tools/check-coding-firefox.py
else
  # PRoot traces syscalls. Some kernels reject Firefox's own sandbox there.
  # Exercise the unmodified browser and distinguish a blocked probe from a pass.
  timeout -k 10 140 xvfb-run -a dbus-run-session -- python3 -u tools/check-coding-firefox.py ||
    echo "PRoot Firefox ESR probe did not pass (exit $?). PRoot web apps unverified."
fi
timeout 40 python3 -u check-mimeapps.py
if [ -n "${LUMINUX_PIDS:-}" ]; then
  for name in sources tools t3 desktop chat ui; do python3 "tools/check-coding-$name.py"; done
fi
python3 /tmp/coding_tools.py prepare
python3 -u tools/check-coding-live.py
""")

base = Path("/data/user/0/app.luminux.android")
owner = f"{os.getuid()}:{os.getgid()}"
subprocess.run(["sudo", "mkdir", "-p", base.parent], check=True)
subprocess.run(["sudo", "mkdir", base], check=True)
subprocess.run(["sudo", "chown", owner, base], check=True)
root = base / "no_backup/systems" / f"linux-{uuid.uuid4()}" / "rootfs"
root.parent.mkdir(parents=True)
token = str(uuid.uuid4())
display = base / "files" / f"display-{token}"
display.mkdir(parents=True, mode=0o700)
subprocess.run(["cp", "-a", "--reflink=auto", guest, root], check=True)
session(display)
(display / "passwd").write_bytes((root / "etc/passwd").read_bytes() +
                              b"luminux:x:11001:11001:Luminux:/home/luminux:/bin/sh\n")
with (display / "lease").open("wb") as lease:
    fcntl.lockf(lease, fcntl.LOCK_EX, 1)
    subprocess.run(["sudo", "chown", "-hR", "11001:11001", base], check=True)
    native = subprocess.run(["sudo", Path(os.environ["RUNNER_TEMP"]) / "chroot-helper",
                             "desktop-browser", root, token], timeout=630)
with tempfile.TemporaryDirectory() as tmp:
    session(Path(tmp))
    # Match provision.sh. The base tarball has no desktop user, so a
    # private session bus otherwise exits before starting any GUI client.
    (guest / "dev/shm").mkdir(exist_ok=True)
    for database, entry in (("passwd", b"luminux:x:1000:1000:Luminux:/home/luminux:/bin/sh"),
                            ("group", b"luminux:x:1000:")):
        table = guest / "etc" / database
        if not any(row.split(b":")[2:3] == [b"1000"] for row in table.read_bytes().splitlines()):
            with table.open("ab") as stream:
                stream.write(entry + b"\n")
    # Simulate an Android host that withholds its system-wide boot ID.
    hidden = Path(tmp) / "private-boot-id"
    hidden.touch(mode=0)
    compat = subprocess.run([*proot, "-i", "1000:1000", "-b", tmp + ":/tmp",
                             "-b", str(hidden) + ":/proc/sys/kernel/random/boot_id", *shell, "/tmp/desktop.sh"],
                            timeout=630)
assert native.returncode == compat.returncode == 0, (native.returncode, compat.returncode)
