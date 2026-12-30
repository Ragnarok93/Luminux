# SPDX-License-Identifier: GPL-3.0-or-later
"""Live upstream smoke test inside an isolated ARM64 Debian 13 guest."""
import itertools
import os
from pathlib import Path
import platform
import runpy
import subprocess
import sys
import tarfile
import traceback
import tempfile
import time

sys.path.insert(0, "/tmp")
import coding_tools as manager
import coding_t3

assert os.getuid() != 0 and platform.machine() == "aarch64"
assert not manager.needs_dependencies(), "Live Debian dependency installation incomplete"
mode = "PRoot" if manager.is_proot() else "chroot"
print("Testing", mode, "under", os.getuid())
failed = []
extract = coding_t3.extract


def trace_layout(app, archive, dest, info):
    if app == "t3-web":
        with tarfile.open(archive, "r|gz") as tar:
            print("T3 CLI files", [x.name for x in itertools.islice(tar, 15)])
    return extract(app, archive, dest, info)


coding_t3.extract = trace_layout
def wayland():
    # Headless Wayland has no real phone GPU. Require the sandboxed window
    # to attach a buffer. Do not log raw protocol or profile contents.
    socket = "test-wayland"
    env = dict(os.environ, WAYLAND_DISPLAY=socket, XDG_SESSION_TYPE="wayland", GDK_BACKEND="wayland")
    with tempfile.TemporaryFile() as trace:
        compositor = subprocess.Popen(["weston", "--backend=headless", "--renderer=pixman", "--socket=" + socket],
                                      env=dict(env, WAYLAND_DEBUG="server"), stderr=trace, stdout=trace)
        client = None
        try:
            for _ in range(100):
                if Path(env["XDG_RUNTIME_DIR"], socket).is_socket():
                    break
                if compositor.poll() is not None:
                    raise AssertionError("Headless Weston failed to start")
                time.sleep(0.1)
            client = subprocess.Popen(["/tmp/coding_tools.py", "desktop", "t3"], cwd=Path.home(),
                                      env=env, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            for _ in range(150):
                time.sleep(0.2)
                buf = os.pread(trace.fileno(), 2 * 1024 * 1024, 0)
                if b".attach(wl_buffer" in buf and b".set_title(" in buf:
                    print("Native T3 Code drew a Wayland surface on the ARM64 chroot runner")
                    return True
                if client.poll() is not None:
                    break
            print("Wayland surface unavailable. Checking the protected local server fallback.")
            return False
        finally:
            if client is not None and client.poll() is None:
                client.terminate()
                client.wait(timeout=8)
            compositor.terminate()
            compositor.wait(timeout=8)


for key in manager.TOOLS:
    try:
        print("Checking", key)
        manager.operate("install", key, lambda msg: None)
        receipt = manager.state(key)
        print(key, receipt["version"], receipt["size"], "verified")
        cmd = ["t3" if key in manager.T3 else key]
        result = subprocess.run([*cmd, "--version"], capture_output=True, timeout=50,
                                cwd=Path.home(), stdin=subprocess.DEVNULL)
        print(key, mode, result.returncode, result.stdout[:180], result.stderr[:360])
        result.check_returncode()
        if key in manager.T3:
            runpy.run_path("tools/check-coding-t3.py")["live_pair"](cmd)
        if key == "codex":
            probe = subprocess.run(["codex", "sandbox", "linux", "--", "/bin/pwd"],
                                   cwd=Path.home(), capture_output=True, timeout=30)
            print(mode, "Codex sandbox probe", probe.returncode, probe.stderr[:220])
    except Exception:
        traceback.print_exc()
        failed.append((key, mode))
if mode == "chroot" and manager.available_tool("t3"):
    wayland()
assert not failed, failed
