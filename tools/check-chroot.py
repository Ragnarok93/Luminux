"""Exercise the packaged helper, including the app's lock-based stop protocol."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

helper, base, path = sys.argv[1:]
root = Path(path)
subprocess.run(["sudo","grep","-qx","luminux",root/"home/luminux/inputcheck"],check=True)
subprocess.run(["sudo","rm",root/"home/luminux/inputcheck",root/"home/luminux/runuid"],check=True)
token = str(uuid.uuid4())
tmp = Path(base)/"files"/("display-"+token)
tmp.mkdir(mode=0o700,parents=True)
(tmp/"luminux-stack.so").write_bytes(Path("guest/luminux-stack.so").read_bytes())
(tmp/"luminux-stack.so").chmod(0o400)
(tmp/"desktop.sh").write_bytes(b"geometry=1920x1080\n"+Path("tools/desktop.sh").read_bytes())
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
job = subprocess.Popen(cmd)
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
    # Connect as the simulated app user.
    subprocess.run(["sudo","-u","#11001","-g","#11001","/usr/bin/python3","/tmp/read-frame.py",tmp/"screen",root,"11001",tmp/"desktop-chroot.png"],check=True)
    subprocess.run(["sudo","cp",tmp/"desktop-chroot.png","desktop-chroot.png"],check=True)
    subprocess.run(["sudo","cp",tmp/"desktop-chroot.cube.png","desktop-chroot.cube.png"],check=True)
finally:
    lease.close()
    status=job.wait(timeout=12)
assert status == 0
assert subprocess.run(["pgrep","-x","Xvnc|lxqt-panel|qterminal|pcmanfm-qt"]).returncode==1
assert not os.path.ismount(root/"dev") and not os.path.ismount(root/"proc")
assert (root/"etc/passwd").read_bytes()==original
print("Chroot app-lock release stopped the desktop and removed private mounts")
