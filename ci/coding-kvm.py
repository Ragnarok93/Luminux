# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the actual Store guest under PRoot. Boot it as an ordinary chroot user."""
import fcntl
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import uuid

sp.run(["python3", "-I", "tools/check-fex.py"], check=True)
sp.run(["python3", "-I", "tools/check-native-fex.py"], check=True)
sp.run(["python3", "-I", "tools/check-kvm-services.py"], check=True)
assets = Path("app/src/main/assets")
with tempfile.TemporaryDirectory() as stage:
    work = Path(stage)
    root = work / "root"
    root.mkdir()
    sp.run(["tar", "-xzf", next(Path("app/build/fixtures").glob("9ecb*")), "-C", root], check=True)
    (root / "etc/resolv.conf").unlink(missing_ok=True)
    shutil.copyfile("/etc/resolv.conf", root / "etc/resolv.conf")
    tmp = work / "assets"
    tmp.mkdir()
    for path in [*assets.glob("coding_*.py"), *assets.glob("kvm_*.py"), *assets.glob("kvm_*.sh"), assets/"cutefish-store.py",
                 assets/"native_fex.py",
                 *Path("tools").glob("check-kvm-*.py")]:
        shutil.copy(path, tmp)
    shutil.copytree(assets/"coding-icons", tmp/"coding-icons")
    shutil.copy(assets/"cutefish-chromium.py", tmp/"luminux-browser")
    # Inject the synthetic provider and CLI probe only into the CI image.
    init = tmp/"kvm_init.sh"
    before = "    exec /usr/bin/python3 -I /usr/local/lib/kvm_agent.py"
    source = init.read_text()
    assert source.count(before) == 1
    init.write_text(source.replace(before, Path("tools/check-kvm-guest.sh").read_text() + before))
    proot = ["proot/src/proot", "--kill-on-exit", "-0", "-r", root, "-w", "/", "-b", str(tmp)+":/tmp"]
    for entry in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
        proot += ["-b", "/" + entry]
    prepare = Path("tools/apt.sh").read_text() + """
export DEBIAN_FRONTEND=noninteractive
refresh_apt
install_apt --no-install-recommends ca-certificates python3 libglib2.0-bin
mkdir -p /opt/luminux-cutefish/current/store
live_store install-luminux-kvm
install_apt --no-install-recommends xauth xvfb tigervnc-standalone-server python3-pyqt6 python3-tk qt6-qpa-plugins libqt6svg6 fonts-dejavu-core
"""
    sp.run([*proot, "/usr/bin/env", "-i", "HOME=/root", "SHELL=/bin/sh", "LANG=C.UTF-8",
            "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "/bin/sh", "-ec", prepare], check=True)
    base = Path("/data/user/0/app.luminux.android")
    sp.run(["sudo", "mkdir", "-p", base.parent], check=True)
    sp.run(["sudo", "mkdir", base], check=True)
    sp.run(["sudo", "chown", f"{os.getuid()}:{os.getgid()}", base], check=True)
    guest = base / "no_backup/systems" / f"linux-{uuid.uuid4()}" / "rootfs"
    guest.parent.mkdir(parents=True)
    shutil.move(root, guest)
    token = str(uuid.uuid4())
    display = base / "files" / f"display-{token}"
    display.parent.mkdir()
    shutil.move(tmp, display)
    display.chmod(0o700)
    (guest / "home/luminux").mkdir(exist_ok=True, parents=True)
    (display / "passwd").write_bytes((guest / "etc/passwd").read_bytes() +
                               b"luminux:x:11001:11001:Luminux:/home/luminux:/bin/sh\n")
    (display / "desktop.sh").write_text("""set -eu
cd /tmp
export XDG_RUNTIME_DIR=/tmp/runtime
mkdir -p -m700 "$XDG_RUNTIME_DIR"
if [ -f /home/luminux/profile ]; then
    grep -q '^from-android$' /home/luminux/profile
    exec python3 -I -u /tmp/check-kvm-boot.py external
fi
python3 -I -u /tmp/check-kvm-workspace.py
python3 -I -u /tmp/check-kvm-resources.py
python3 -I -u /tmp/check-kvm-integrated.py
if [ "$(getconf PAGESIZE)" = 4096 ]; then
    export LUMINUX_KVM=1
    python3 -I -u /tmp/native_fex.py setup
    python3 -I -u /tmp/native_fex.py status
    hello=$(find /opt/luminux-cutefish/native-fex -path '*/root/usr/bin/hello' -type f)
    LC_ALL=C python3 -I /tmp/native_fex.py run "$hello" | grep -Fx 'Hello, world!'
    test -z "$(dpkg --print-foreign-architectures)"
    unset LUMINUX_KVM
fi
timeout 40 python3 -I -u /tmp/check-kvm-graphics.py
python3 -I -u /tmp/check-kvm-routing.py
python3 -I /tmp/check-kvm-payload.py /tmp
python3 /tmp/coding_tools.py install codex
timeout 30 python3 -I -u /tmp/check-kvm-store.py
python3 -I -u /tmp/check-kvm-boot.py codex
python3 /tmp/coding_tools.py install chatgpt
python3 -I -u /tmp/check-kvm-boot.py chatgpt
timeout 30 xvfb-run -a /usr/bin/python3 -I /tmp/check-kvm-apps.py
timeout 45 xvfb-run -a /usr/bin/python3 -I /tmp/check-kvm-viewer.py /tmp/kvm_viewer.py
""")
    with (display / "lease").open("wb") as lease:
        fcntl.lockf(lease, fcntl.LOCK_EX, 1)
        sp.run(["sudo", "chown", "-hR", "11001:11001", base], check=True)
        helper = Path(os.environ["RUNNER_TEMP"]) / "chroot-helper"
        sp.run(["sudo", "timeout", "400", "python3", "-u", "tools/check-home-mount.py",
                helper, "kvm", guest, token], check=True)
        sp.run(["sudo", helper, "desktop",
                guest, token], check=True, timeout=850)
