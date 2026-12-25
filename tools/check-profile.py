"""Exercise one catalog desktop with both real ARM64 launchers in Actions."""
import fcntl
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid



def save_evidence(session, runtime):
    for image in session.glob("wayland*.png"):
        if not image.is_symlink() and image.is_file():
            shutil.copyfile(image, f"{runtime}-{image.name}")
    for file in ("graphics", "cube.log", "gl.txt"):
        report = session / file
        if not report.is_symlink() and report.is_file():
            print(report.read_text(errors="replace")[:1200], flush=True)


def stage_retry(session):
    (session/"bin").mkdir()
    shim=session/"bin"/"vkcube"
    shim.write_text("""#!/bin/sh
set -eu
test -z "${MESA_VK_WSI_PRESENT_MODE:-}" || exit 45
if [ -e /tmp/test-vulkan-fifo-6.busy ]; then
    test "$2" = wayland && test "$8" = --present_mode && test "$9" = 2 || exit 43
elif [ -e /tmp/test-vulkan-mailbox-7.busy ]; then
    test "$2" = wayland && test "$8" = --present_mode && test "$9" = 1 || exit 44
elif [ -e /tmp/test-vulkan-mailbox-copy-8.busy ]; then
    test "$2" = wayland && test "$8" = --present_mode && test "$9" = 1 || exit 46
    test "${MESA_VK_WSI_DEBUG:-}" = sw,noshm || exit 47
else
    test "${8:-}" != --present_mode || exit 49
fi
if [ ! -e /tmp/test-vulkan-mailbox-copy-8.busy ]; then
    test "${MESA_VK_WSI_DEBUG:-}" != sw,noshm || exit 48
fi
if [ "$2" = wayland ]; then
    test -z "${DISPLAY:-}"
    test "$4" = 384 && test "$6" = 384 || exit 42
    if [ -e /tmp/test-vulkan-3.busy ]; then exit 41; fi
else
    test -n "${DISPLAY:-}"
    test -z "${WAYLAND_DISPLAY:-}"
fi
test -z "${GALLIUM_DRIVER:-}${MESA_LOADER_DRIVER_OVERRIDE:-}${LIBGL_KOPPER_DRI2:-}${LIBGL_ALWAYS_SOFTWARE:-}"
exec /usr/bin/vkcube "$@"
""")
    shim.chmod(0o700)


def check_desktop(command, panel, directory, name, expected, lease=None):
    uid = 11001 if lease else os.getuid()
    probe = ["pgrep", "-u", str(uid), "-x", panel]
    proc = subprocess.Popen(command)
    try:
        for _ in range(100):
            assert proc.poll() is None, f"{name} stopped during startup"
            if subprocess.run(probe).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError(f"{name} did not start {panel}")
        time.sleep(5)
        # Supply the reader on stdin. The isolated UID need not access the
        # repository, and only the parent writes the evidence to the job.
        reader = ["/usr/bin/python3", "-u", "-", directory, "--debian"]
        if lease:
            reader = ["sudo", "setpriv", "--clear-groups", "--reuid=11001", "--regid=11001", *reader]
        assert proc.poll() is None
        subprocess.run(probe, check=True)
        terminal = {"lxqt-panel": "qterminal", "xfce4-panel": "xfce4-terminal", "plasmashell": "konsole"}[panel]
        subprocess.run(["pgrep", "-u", str(uid), "-x", terminal], check=True)
        subprocess.run(["pgrep", "-u", str(uid), "-x", "labwc"], check=True)
        with open("tools/check-wayland.py", "rb") as source:
            subprocess.run(reader, stdin=source, check=True, timeout=240)
        print(f"Verified {name} panel and Wayland bridge", flush=True)
    finally:
        if lease:
            lease.close()
        else:
            proc.send_signal(signal.SIGQUIT)
        status = proc.wait(timeout=20)
    if lease:
        print(f"Wayland session exit on client disconnect: {status}")
    assert subprocess.run(probe).returncode == 1, "Panel survived session stop"
    assert subprocess.run(["pgrep", "-u", str(uid), "-x", "Xvnc|Xtigervnc|labwc|luminux-wl"]).returncode == 1


def check_profile(profile, environment):
    assert profile == "debian" and environment == "lxqt"
    panel = {"lxqt": "lxqt-panel", "xfce": "xfce4-panel", "plasma": "plasmashell"}[environment]
    name = f"{profile}-{environment}"
    prefix = f"profile={profile}\nenvironment={environment}\n"
    provision = prefix + Path("tools/apt.sh").read_text() + "\n" + Path("tools/provision.sh").read_text()
    desktop = prefix + "wayland=on\ngeometry=1280x720\naudio=on\n" + Path("tools/desktop.sh").read_text()
    guest = Path("/tmp/guest")
    home = guest / "home/luminux"
    home.mkdir(parents=True, exist_ok=True)
    marker = home / f"saved-{uuid.uuid4()}"
    marker.write_text(name)
    proot = ["proot/src/proot", "--kill-on-exit", "-r", guest, "-w", "/"]
    for mount in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
        proot.extend(["-b", "/" + mount])
    shell = ["/usr/bin/env", "-i", "HOME=/home/luminux", "SHELL=/bin/sh",
             "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "LANG=C.UTF-8",
             "TERM=xterm-256color", "/bin/sh"]
    with tempfile.TemporaryDirectory() as stage:
        # A wrong import profile must fail before the package manager or
        # display server can run, even when the guest has valid packages.
        other = "ubuntu" if profile == "debian" else "debian"
        for script in (provision, desktop):
            mismatch = script.replace(f"profile={profile}", f"profile={other}", 1)
            result = subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", mismatch],
                                    timeout=10, stderr=subprocess.PIPE)
            assert result.returncode == 64 and b"does not match" in result.stderr, result.stderr
        # Exercise the Android hard-link fallback even on an ext4 runner.
        shutil.copyfile("luminux-apt.so", Path(stage) / "luminux-apt.so")
        subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", provision],
                       check=True, timeout=1200)
    perl = guest / "usr/bin/perl"
    alias = guest / "usr/bin/perlthanks"
    tool = guest / "usr/bin/perlbug"
    assert perl.is_file() and os.access(perl, os.X_OK)
    assert alias.is_file() and tool.is_file() and not alias.is_symlink()
    assert not alias.samefile(tool) and alias.read_bytes() == tool.read_bytes()
    assert os.access(alias, os.X_OK)
    original = (guest / "etc/passwd").read_bytes()
    with tempfile.TemporaryDirectory() as stage:
        session = Path(stage)
        (session / "shm").mkdir()
        # Cover an absent device, a failed driver copy and a manifest that
        # the Vulkan loader cannot use. No vendor GPU is present on this VM.
        choice = {"lxqt": "none", "plasma": "xclipse", "xfce": "adreno"}[environment]
        expected = "software-no-node" if choice == "none" else "software-driver"
        if environment == "xfce":
            (session / "guest-vk.json").write_text("{}")
            (session / "guest-vk.so").write_bytes(b"invalid")
        shutil.copy("luminux-wl", session / "luminux-wl")
        (session / "desktop.sh").write_text(f"vk_compositor=on\ngpu=auto\nvk_choice={choice}\n" + desktop)
        command = [*proot, "-i", "1000:1000", "-b", stage + ":/tmp", "-b", stage + "/shm:/dev/shm",
                   *shell, "/tmp/desktop.sh"]
        try:
            check_desktop(command, panel, session, name + "-proot", expected)
        finally:
            save_evidence(session, "proot")

    # Keep the PRoot installation intact. Only the disposable clone and
    # private session directory receive Android ownership for native launch.
    base = Path("/data/user/0/app.luminux.android")
    owner = f"{os.getuid()}:{os.getgid()}"
    subprocess.run(["sudo", "mkdir", "-p", base.parent], check=True)
    subprocess.run(["sudo", "mkdir", base], check=True)
    subprocess.run(["sudo", "chown", owner, base], check=True)
    root = base / "no_backup/systems" / f"linux-{uuid.uuid4()}" / "rootfs"
    root.parent.mkdir(parents=True)
    token = str(uuid.uuid4())
    session = base / "files" / f"display-{token}"
    session.mkdir(parents=True, mode=0o700)
    helper = Path(os.environ["RUNNER_TEMP"]) / "chroot-helper"
    try:
        subprocess.run(["cp", "-a", "--reflink=auto", guest, root], check=True)
        shutil.copy("luminux-wl", session / "luminux-wl")
        stage_retry(session)
        (session / "desktop.sh").write_text("export PATH=/tmp/bin:$PATH\n" + desktop)
        accounts = [line for line in original.splitlines() if not line.startswith(b"luminux:")]
        accounts.append(b"luminux:x:11001:11001:Luminux:/home/luminux:/bin/sh")
        (session / "passwd").write_bytes(b"\n".join(accounts) + b"\n")
        with (session / "lease").open("wb") as lease:
            fcntl.lockf(lease, fcntl.LOCK_EX, 1)
            subprocess.run(["sudo", "chown", "-hR", "11001:11001", base], check=True)
            check_desktop(["sudo", helper, "desktop", root, token], panel, session, name + "-chroot",
                          "software-disabled", lease)
    finally:
        subprocess.run(["sudo", "chown", "-hR", owner, base], check=True)
        save_evidence(session, "chroot")
    for folder in ("tmp", "proc", "dev"):
        assert not os.path.ismount(root / folder)
    for tree in (guest, root):
        assert (tree / "etc/passwd").read_bytes() == original
        assert (tree / marker.relative_to(guest)).read_text() == name
    shutil.rmtree(root.parent)
    shutil.rmtree(session)
    print(f"Verified {name} session cleanup, account isolation and saved files", flush=True)


if __name__ == "__main__":
    check_profile(*sys.argv[1:])
