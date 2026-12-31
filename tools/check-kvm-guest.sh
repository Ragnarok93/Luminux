# SPDX-License-Identifier: GPL-3.0-or-later
# Executed only in the disposable CI image as its ordinary desktop user.
if ip route get 10.0.2.2 >/dev/null 2>&1; then exit 1; fi
curl -fsS --retry 2 --max-time 15 https://deb.debian.org/debian/README -o /dev/null
echo LUMINUX_GUEST_HTTPS
if [ -x /opt/app/codex ]; then
    /opt/app/codex --version
    /opt/app/codex sandbox -- /bin/pwd
    echo LUMINUX_GUEST_CODEX_SANDBOX
else
    test -x /opt/app/ChatGPT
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
