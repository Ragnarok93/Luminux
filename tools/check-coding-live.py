# SPDX-License-Identifier: GPL-3.0-or-later
"""Live upstream smoke test inside an isolated ARM64 Debian 13 guest."""
import os
from pathlib import Path
import platform
import signal
import runpy
import subprocess
import sys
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


def sandbox(command, env, title):
    # Keep restricted execution enabled. A missing namespace is a separate
    # capability from installation or startup and should be reported as such.
    with subprocess.Popen(command, env=env, cwd=Path.home(), start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            print(mode, title, "sandbox timed out")
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=8)
            return False
        print(mode, title, "sandbox", proc.returncode, stderr[:220])
        return proc.returncode == 0 and stdout.strip() == os.fsencode(Path.home())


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
        if key == "t3":
            health = """const os = require("os");
                for(const k of ["cpus","availableParallelism","uptime","totalmem","networkInterfaces","userInfo"]) {
                   try { let r=os[k](); console.log(k,Array.isArray(r)?r.length:typeof r); }
                   catch(e) { console.log(k,e.code||e.name); }
                }"""
            subprocess.run([manager.executable(key), "-e", health], timeout=12,
                           env=dict(os.environ, ELECTRON_RUN_AS_NODE="1"))
        if key in manager.T3:
            runpy.run_path("tools/check-coding-t3.py")["live_pair"](cmd)
        if key == "codex":
            exe = manager.executable(key)
            helpers = list(exe.parent.parent.rglob("bwrap"))
            print("Codex helper(s)", [str(path.relative_to(exe.parent.parent)) for path in helpers])
            command = ["codex", "sandbox", "linux", "--", "/bin/pwd"]
            ok = sandbox(command, os.environ, "Codex system")
            for helper in helpers:
                if not ok:
                    env = dict(os.environ, PATH=str(helper.parent) + ":" + os.environ["PATH"])
                    ok = sandbox(command, env, "Codex bundled")
            print(mode, "sandbox available", ok)
            if mode == "PRoot":
                probe = ["bwrap", "--unshare-user", "--unshare-pid", "--ro-bind", "/", "/", "--", "/bin/pwd"]
                sandbox(probe, os.environ, "Debian bubblewrap")
    except Exception:
        traceback.print_exc()
        failed.append((key, mode))
if mode == "chroot" and manager.available_tool("t3"):
    wayland()
assert not failed, failed
