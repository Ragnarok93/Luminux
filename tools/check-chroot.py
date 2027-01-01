"""Exercise the packaged helper, including the app's lock-based stop protocol."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
import uuid

helper, base, path = sys.argv[1:4]
shared = sys.argv[4:] == ["shared"]
root = Path(path)
subprocess.run(["sudo","grep","-qx","luminux",root/"home/luminux/inputcheck"],check=True)
subprocess.run(["sudo","rm",root/"home/luminux/inputcheck",root/"home/luminux/runuid"],check=True)

# A production installation is owned by the app all the way down to the
# rootfs. The negative case simulates an installation under another owner.
if shared:
    with tempfile.TemporaryDirectory() as scratch:
        android = Path(scratch)/"android-chroot"
        subprocess.run(["gcc", "-O2", "-Wall", "-Werror", "-D__ANDROID__",
                        "tools/chroot.c", "tools/test-chroot-inet.c", "-Wl,--wrap=socket",
                        "-o", android], check=True)
        def session(binary):
            return subprocess.run(["sudo", binary, "shell", root], text=True,
                                  input="id -G\nexit 0\n", capture_output=True, timeout=15)
        assert session(android).returncode == 125, "accepted a mismatched installation owner"
        subprocess.run(["sudo", "chown", "11001:11001", root.parent], check=True)
        ordinary = session(helper)
        assert ordinary.returncode == 0 and ordinary.stdout.split() == ["11001"], ordinary
        permitted = session(android)
        assert permitted.returncode == 0 and sorted(permitted.stdout.split()) == ["11001", "3003"], permitted
        for kind in ("UDP", "TCP"):
            assert f"Native chroot IPv4 {kind} socket:" in permitted.stderr, permitted
        print("Verified Android-only Internet group, no capabilities and offline shell on socket denial")

# Fork directly so the test does not depend on interactive shell job
# control, /dev/null or whether ash sends SIGHUP to a background job.
# Never pipe the child's output, which could mask an early helper exit.
marker = ".shell-job-" + str(uuid.uuid4())
written = root/"home/luminux"/marker
program = root/"home/luminux"/(marker + ".test")
with tempfile.TemporaryDirectory() as scratch:
    binary = Path(scratch)/"writer"
    subprocess.run(["gcc", "-static", "-x", "c", "-o", binary, "-"], check=True, text=True, input=r"""
#include <unistd.h>
#include <fcntl.h>
#include <stdio.h>
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    pid_t child = fork();
    if (child != 0) return child < 0;
    if (setsid() < 0) return 2;
    sleep(1);
    int fd = open(argv[1], O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (fd < 0) return 3;
    dprintf(fd, "%u\n", (unsigned)geteuid());
    return close(fd);
}
""")
    subprocess.run(["sudo", "install", "-m", "755", binary, program], check=True)
try:
    commands = f"./{program.name} {marker} || exit 99\nexit 23\n"
    shell = subprocess.run(["sudo", helper, "shell", root], input=commands, text=True,
                           stdout=subprocess.DEVNULL, timeout=15)
    assert shell.returncode == 23, shell.returncode
    subprocess.run(["sudo", "grep", "-qx", "11001", written], check=True)
finally:
    subprocess.run(["sudo", "rm", "-f", written, program], check=True)
print("Verified interactive shell exit status and unprivileged orphan completion before Home detaches")

token = str(uuid.uuid4())
tmp = Path(base)/"files"/("display-"+token)
tmp.mkdir(mode=0o700,parents=True)
(tmp/"luminux-stack.so").write_bytes(Path("guest/luminux-stack.so").read_bytes())
(tmp/"luminux-stack.so").chmod(0o400)
preamble = b"geometry=1920x1080\nrefresh=120\n"
if shared:
    # Fill a deliberately unread root-manager capture pipe before starting
    # the GUI. The session must still draw, accept input and stop normally.
    preamble += b"dd if=/dev/zero bs=4096 count=512 2>/dev/null || exit 89\n"
    # Exercise a detached descendant that ignores a graceful stop.
    preamble += b"""set -e
    grep -Eq '^[^ ]+ /proc proc ro[, ]' /proc/mounts
    readlink /proc/self/ns/pid > /tmp/pid-ns
    (sh -c 'trap "" TERM; echo $$ > /tmp/orphan; exec sleep 120' &)
"""
(tmp/"desktop.sh").write_bytes(preamble+Path("tools/desktop.sh").read_bytes())
original = (root/"etc/passwd").read_bytes()
assert b"luminux:x:1000:" in original
(tmp/"passwd").write_bytes(original.replace(b"luminux:x:1000:1000:",b"luminux:x:11001:11001:"))
# Same blocked lock paths as PRoot, now under the real app UID.
for lock in ("auth-c", "auth-l"):
    (tmp/lock).mkdir()
(tmp/".X81-lock").write_text("%10d\n" % 1)
lease = open(tmp/"lease","wb")
subprocess.run(["sudo","chown","-R","11001:11001",tmp],check=True)
cmd = ["sudo",helper,"desktop",root,token]
assert subprocess.run(cmd+["127"],timeout=10).returncode == 125
assert subprocess.run(cmd+["/dev/dri/card0"],timeout=10).returncode == 125
assert subprocess.run(cmd+["kgsl-3d0"],timeout=10).returncode == 125
assert subprocess.run(cmd+["kgsl","128"],timeout=10).returncode == 125
def check_missing_lock(location):
    # Exit 125 alone also happens on path failures. Require evidence that
    # the helper reached the unprivileged session supervisor.
    result = subprocess.run(["sudo", helper, "desktop", location, token],
                            timeout=10, capture_output=True, text=True)
    assert result.returncode == 125 and "No active Luminux session" in result.stderr, result.stderr

check_missing_lock(root)
if shared:
    denied = subprocess.run(["sudo", helper.removesuffix("-EINVAL")+"-EPERM", "desktop", root, token],
                            timeout=10, capture_output=True, text=True)
    assert denied.returncode == 125 and "private PID namespace unavailable" in denied.stderr, denied.stderr
    browser = subprocess.run(["sudo", helper, "desktop-browser", root, token],
                             timeout=15, capture_output=True, text=True)
    assert browser.returncode == 125 and "Keeping standard chroot" in browser.stderr, browser.stderr
    assert "No active Luminux session" in browser.stderr, browser.stderr
    denied = subprocess.run(["sudo", helper.removesuffix("-EINVAL")+"-EPERM", "desktop-browser", root, token],
                            timeout=15, capture_output=True, text=True)
    assert denied.returncode == 125 and "private PID namespace unavailable" in denied.stderr, denied.stderr
    assert "No active Luminux session" not in denied.stderr, denied.stderr
    print("Verified browser namespace fallback on missing PID support and refusal on permission denial")
if Path("/data/user/0").is_symlink():
    check_missing_lock(root.resolve(strict=True))
    print("Verified both Android path spellings reach the session lease check")
# Android storage aliases must not permit links under the app directory.
other = str(uuid.uuid4())
link = tmp.with_name("display-" + other)
link.symlink_to(tmp.name)
try:
    result = subprocess.run(["sudo", helper, "desktop", root, other],
                            timeout=10, capture_output=True, text=True)
    assert result.returncode == 125 and link.name in result.stderr, result.stderr
finally:
    link.unlink()
print("Rejected symlinked session directory")
assert subprocess.run([helper,"desktop",root,token]).returncode == 125
fcntl.lockf(lease,fcntl.LOCK_EX,1)
if shared:
    sibling = subprocess.Popen(["sudo","-u","#11001","-g","#11001","/usr/bin/python3","-c",
        "print('ready',flush=True);input()"],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    assert sibling.stdout.readline().strip() == b"ready"
job = subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) if shared else subprocess.Popen(cmd)
try:
    for i in range(60):
        assert job.poll() is None, "desktop exited early"
        if subprocess.run(["pgrep","-x","qterminal"]).returncode == 0:
            break
        time.sleep(1)
    time.sleep(8)
    assert job.poll() is None
    assert not os.path.ismount(root/"dev") and not os.path.ismount(root/"proc")
    assert not os.path.ismount(root/"tmp")
    def read_session(name):
        return subprocess.check_output(["sudo","cat",tmp/name],text=True).strip()
    assert read_session("graphics").splitlines()[5] == ("shared" if shared else "private")
    if shared:
        assert read_session("pid-ns")==os.readlink("/proc/self/ns/pid")
        orphan = Path("/proc")/str(int(read_session("orphan")))
        assert orphan.exists()
    # Connect as the simulated app user.
    subprocess.run(["sudo","-u","#11001","-g","#11001","/usr/bin/python3","/tmp/read-frame.py",tmp/"screen",root,"11001",tmp/"desktop-chroot.png"],check=True)
    subprocess.run(["sudo","cp",tmp/"desktop-chroot.png","desktop-chroot.png"],check=True)
    subprocess.run(["sudo","cp",tmp/"desktop-chroot.gears.png","desktop-chroot.gears.png"],check=True)
    subprocess.run(["sudo","cp",tmp/"desktop-chroot.cube.png","desktop-chroot.cube.png"],check=True)
finally:
    lease.close()
    status=job.wait(timeout=12)
if shared:
    assert b"Native chroot: shared" in job.stdout.read()
    job.stdout.close()
    print("Verified chroot stayed responsive with a saturated su log pipe")
    assert sibling.poll() is None
    sibling.communicate(input=b"done\n",timeout=5)
    assert sibling.returncode==0
    assert not orphan.exists()
    print("Verified read-only proc, detached child cleanup and survival of unrelated same-UID process")
assert status == 0
assert subprocess.run(["pgrep","-x","Xvnc|lxqt-panel|qterminal|pcmanfm-qt"]).returncode==1
assert not os.path.ismount(root/"dev") and not os.path.ismount(root/"proc")
assert (root/"etc/passwd").read_bytes()==original
print("Chroot app-lock release stopped the desktop and removed private mounts")

if shared:
    # Launch a fresh Wayland session through the same private mount helper.
    token=str(uuid.uuid4())
    wl=tmp.with_name("display-"+token)
    wl.mkdir(mode=0o700)
    (wl/"passwd").write_bytes(original.replace(b"luminux:x:1000:1000:",b"luminux:x:11001:11001:"))
    # Exercise a post-probe Wayland failure without replacing the Xwayland
    # renderer. Only the third test request sees the simulated early exit.
    (wl/"bin").mkdir()
    shim=wl/"bin"/"vkcube"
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
    (wl/"desktop.sh").write_bytes(b"wayland=on\nexport PATH=/tmp/bin:$PATH\n"+Path("tools/desktop.sh").read_bytes())
    for name in ["luminux-stack.so","luminux-wl"]:
        (wl/name).write_bytes(Path("guest",name).read_bytes())
        (wl/name).chmod(0o700)
    subprocess.run(["sudo","cp","tools/check-wayland.py","/tmp/check-wayland.py"],check=True)
    with open(wl/"lease","wb") as guard:
        subprocess.run(["sudo","chown","-R","11001:11001",wl],check=True)
        fcntl.lockf(guard,fcntl.LOCK_EX,1)
        job=subprocess.Popen(["sudo",helper,"desktop",root,token])
        try:
            subprocess.run(["sudo","-u","#11001","-g","#11001","python3","/tmp/check-wayland.py",wl],check=True)
            assert subprocess.run(["pgrep","-x","Xvnc"]).returncode==1
        finally:
            subprocess.run(["sudo","cp",wl/"wayland-after.png","wayland-chroot.png"])
            subprocess.run(["sudo","cp",wl/"wayland-cube.png","wayland-chroot-cube.png"])
            subprocess.run(["sudo","cp",wl/"wayland-gears.png","wayland-chroot-gears.png"])
            subprocess.run(["sudo","cp",wl/"wayland-retry.png","wayland-retry.png"])
            for mode in ("fifo","mailbox","mailbox-copy"):
                subprocess.run(["sudo","cp",wl/f"wayland-{mode}.png",f"wayland-{mode}.png"])
            guard.close()
            job.wait(timeout=15)
    assert subprocess.run(["pgrep","-x","labwc|luminux-wl|qterminal|lxqt-panel"]).returncode==1
    print("Verified Wayland teardown under shared-PID chroot")
