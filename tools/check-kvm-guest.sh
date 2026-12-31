# SPDX-License-Identifier: GPL-3.0-or-later
# Executed only in the disposable CI image as its ordinary desktop user.
python3 -I -u - <<'PY'
import os, pwd, stat, subprocess, time
from pathlib import Path

home = Path.home()
assert os.getuid() == os.getgid() == 11001
assert pwd.getpwuid(os.getuid()).pw_name == "luminux"
assert home == Path("/home/luminux") == Path.cwd()
mount, = (line.split() for line in Path("/proc/mounts").read_text().splitlines()
          if line.split()[1] == str(home))
assert mount[2] == "9p" and {"rw", "nosuid", "nodev"} <= set(mount[3].split(","))
project = home / "shared-ci"
source = project / "host.txt"
for path, mode in ((home, 0o700), (project, 0o700), (source, 0o600)):
    info = path.stat()
    assert info.st_uid == info.st_gid == 11001 and stat.S_IMODE(info.st_mode) == mode

key = "external"
if Path("/opt/app/codex").is_file():
    key = "codex"
elif Path("/opt/app/ChatGPT").is_file():
    key = "chatgpt"
if key == "chatgpt":
    assert (project / "codex.txt").is_file() and (project / ".git/index").is_file()
challenge = source.read_text()
os.umask(0o077)
temp = project / "guest.tmp"
temp.write_text(challenge)
response = project / (key + ".txt")
temp.replace(response)
deadline = time.monotonic() + 30
while source.read_text() != "updated:" + challenge:
    assert time.monotonic() < deadline, "Cutefish replacement invisible in the guest"
    time.sleep(.1)
if key != "chatgpt":
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
subprocess.run(["git", "add", "--", response.name], cwd=project, check=True)
assert subprocess.check_output(["git", "show", ":" + response.name], cwd=project, text=True) == challenge
print("LUMINUX_GUEST_HOME", key)
PY
if ip route get 10.0.2.2 >/dev/null 2>&1; then exit 1; fi
curl -fsS --retry 2 --max-time 15 https://deb.debian.org/debian/README -o /dev/null
echo LUMINUX_GUEST_HTTPS
if [ -x /opt/app/codex ]; then
    /opt/app/codex --version
    /opt/app/codex sandbox -- /bin/pwd
    echo LUMINUX_GUEST_CODEX_SANDBOX
    QT_QPA_PLATFORM=xcb python3 -I -u - <<'PY'
import os, runpy
from pathlib import Path
assert os.environ["LUMINUX_INTEGRATED"] == "1"
gui = runpy.run_path("/usr/local/lib/coding_chat.py")
app = gui["QApplication"](["luminux-codex"])
window = gui["Chat"](Path("/opt/app/codex"), os.environ.copy())
window.show()
app.processEvents()
assert window.isVisible() and "Codex" in window.windowTitle()
window.close()
print("LUMINUX_GUEST_CODEX_WINDOW")
PY
elif [ -x /opt/app/ChatGPT ]; then
    if command -v ldd >/dev/null && ldd /opt/app/ChatGPT | grep 'not found'; then exit 1; fi
fi

# Simulate the final GET a browser makes after a successful authorization.
# The test opens this port separately in the guest and in the chroot.
curl -fs --retry 90 --retry-delay 2 --retry-connrefused --max-time 15 \
    'http://127.0.0.1:48423/auth/callback?code=synthetic&state=ci-test' -o /dev/null &

if [ -x /opt/app/ChatGPT ]; then
    # Electron destroys helper windows during startup. Poll the WM's
    # top-level client list and tolerate a window closing between queries.
    python3 -I -u - <<'PY' &
import os, re, subprocess, time
def output(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=6, text=True).stdout
# The host owns the deadline, starting when the app command is accepted.
report = time.monotonic() + 100
seen = {}
classes = set()
while True:
    visible = {}
    for win in re.findall(r'0x[0-9a-fA-F]+', output("xprop", "-root", "_NET_CLIENT_LIST")):
        props = output("xprop", "-id", win, "_NET_WM_PID", "WM_CLASS")
        classes.update(row for row in props.splitlines() if row.startswith("WM_CLASS"))
        pid = re.search(r"_NET_WM_PID.*?= (\d+)", props)
        if not pid or os.path.realpath("/proc/"+pid[1]+"/exe") != "/opt/app/ChatGPT":
            continue
        info = output("xwininfo", "-id", win)
        width = re.search(r"Width: (\d+)", info)
        height = re.search(r"Height: (\d+)", info)
        if ("Map State: IsViewable" in info and width and int(width[1]) >= 300
                and height and int(height[1]) >= 200):
            visible[win] = seen.get(win, time.monotonic())
    if any(time.monotonic()-stamp >= 3 for stamp in visible.values()):
        break
    if time.monotonic() >= report:
        print("Visible client classes:", sorted(classes))
        report = time.monotonic() + 100
    seen = visible
    time.sleep(2)
print("LUMINUX_GUEST_CHATGPT_WINDOW")
PY
fi
