# SPDX-License-Identifier: GPL-3.0-or-later
"""Live upstream smoke test inside an isolated ARM64 Debian 13 guest."""
import contextlib
import os
from pathlib import Path
import platform
import re
import signal
import runpy
import subprocess
import sys
import traceback
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, "/tmp")
import coding_tools as manager

assert os.getuid() != 0 and platform.machine() == "aarch64"
if sys.argv[1:2] == ["--native"]:
    # Exercise the production launcher, excluding its fallback dialog and
    # loopback browser. Neither should count as the app's own window.
    import coding_t3
    key = sys.argv[2]
    if key == "codex":
        import coding_chat
        # The real window, with no sign-in, model invocation or project.
        sys.exit(coding_chat.launch(manager.executable(key), manager.environment(key)))
    assert key in ("t3", *manager.DESKTOPS)
    env = manager.environment(key)
    if key == "t3":
        env.update(coding_t3.LOCAL)
    try:
        manager.native_app(key, manager.executable(key), env)
    except (manager.Problem, coding_t3.DesktopUnavailable) as exc:
        print(key, "native startup failed:", exc)
        sys.exit(1)
    sys.exit(0)

assert not manager.needs_dependencies(), "Live Debian dependency installation incomplete"
mode = "PRoot" if manager.is_proot() else "chroot"
print("Testing", mode, "under", os.getuid())
failed = []


def sandbox(command, env, title, cwd=Path.home()):
    # Keep restricted execution enabled. A missing namespace is a separate
    # capability from installation or startup and should be reported as such.
    with subprocess.Popen(command, env=env, cwd=cwd, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            print(mode, title, "sandbox timed out")
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=8)
            return False
        print(mode, title, "sandbox", proc.returncode, stderr[:220])
        return proc.returncode == 0 and stdout.strip() == os.fsencode(cwd)


def dependencies(key):
    # executable() validates the installed ELF header and AArch64 machine.
    program = manager.executable(key)
    assert os.access(program, os.X_OK), f"{key} executable permission missing"
    result = subprocess.run(["/usr/bin/ldd", str(program)], cwd=Path.home(),
                            env=dict(manager.environment(key), LC_ALL="C"), timeout=15,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    missing = [line.strip() for line in result.stdout.splitlines() if b"not found" in line]
    assert not result.returncode and not missing, (key, "ldd", missing or result.stdout[:400])
    print(mode, key, "ARM64 ELF and shared libraries verified")


@contextlib.contextmanager
def package_layout(key):
    # Observe the verified .deb stream once. On failure log only a few
    # executable/resource locations, never request URLs or file contents.
    if key not in manager.DESKTOPS:
        yield
        return
    import coding_desktop
    selected = coding_desktop._selected
    landmarks = {Path(coding_desktop.EXECUTABLES[key]).name.lower(), "app.asar", "codex",
                 "language_server", "opencode-cli"}
    paths = []

    def observe(tool, path):
        if (len(paths) < 8 and path.name.lower() in landmarks and
                re.fullmatch(r"(?:usr|opt)/[A-Za-z0-9_./+-]{1,120}", str(path))):
            paths.append(str(path))
        return selected(tool, path)

    with patch.object(coding_desktop, "_selected", observe):
        try:
            yield
        except Exception:
            if paths:
                print(mode, key, "package layout", paths)
            raise


def stop_group(proc):
    if proc is None:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=3)
    # A launcher can exit before its renderer or private bus.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=3)


def drew_window(trace):
    # Match the buffer to a toplevel, ignoring cursors and other surfaces.
    for xdg, surface in re.findall(rb"\.get_xdg_surface\(new id (xdg_surface[@#]\d+), (wl_surface[@#]\d+)\)", trace):
        if xdg + b".get_toplevel(" in trace:
            _, attached, after = trace.partition(surface + b".attach(wl_buffer")
            if attached and surface + b".commit(" in after:
                return True
    return False


def wayland(key):
    # Each app gets a fresh compositor and a private session bus. No raw
    # protocol, account data, browser output or pairing URLs in the CI log.
    socket = "test-wayland-" + key
    env = dict(os.environ, WAYLAND_DISPLAY=socket, XDG_SESSION_TYPE="wayland", GDK_BACKEND="wayland",
               XDG_CURRENT_DESKTOP="Cutefish", QT_QPA_PLATFORM="wayland", MOZ_ENABLE_WAYLAND="1")
    env.pop("DISPLAY", None)
    env.pop("XAUTHORITY", None)
    with tempfile.TemporaryFile() as trace, tempfile.TemporaryFile() as errors:
        compositor = subprocess.Popen(["weston", "--backend=headless", "--renderer=pixman",
                                       "--shell=kiosk-shell.so", "--socket=" + socket],
                                      env=dict(env, WAYLAND_DEBUG="server"), start_new_session=True,
                                      stderr=trace, stdout=trace)
        client = None
        try:
            for _ in range(50):
                if Path(env["XDG_RUNTIME_DIR"], socket).is_socket():
                    break
                if compositor.poll() is not None:
                    raise AssertionError("Headless Weston failed to start")
                time.sleep(0.1)
            else:
                raise AssertionError("Headless Weston socket timeout")
            client = subprocess.Popen(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()),
                                       "--native", key], cwd=Path.home(), env=env, start_new_session=True,
                                      stdin=subprocess.DEVNULL, stderr=errors)
            deadline = time.monotonic() + (30 if mode == "chroot" else 12)
            buf = b""
            while time.monotonic() < deadline:
                time.sleep(0.25)
                buf = os.pread(trace.fileno(), 4 * 1024 * 1024, 0)
                if client.poll() is not None or compositor.poll() is not None:
                    break
                if drew_window(buf):
                    time.sleep(1)
                    if client.poll() is None and compositor.poll() is None:
                        print(mode, key, "drew a native Wayland window")
                        return True
                    break
            print(mode, key, "no stable Wayland window", "launcher", client.poll(), "Weston", compositor.poll(),
                  "toplevel", b".get_toplevel(" in buf, "buffer", b".attach(wl_buffer" in buf)
            diagnostics = os.pread(errors.fileno(), 65536, 0).lower()
            for hint in (b"dbus-run-session", b"dbus-daemon", b"permission denied", b"failed to bind", b"machine-id",
                         b"no such file", b"connection refused", b"operation not permitted", b"traceback", b"importerror",
                         b"cannot open shared object", b"platform plugin", b"no space left", b"not supported"):
                if hint in diagnostics:
                    print(mode, key, "launcher reported", hint.decode())
            return False
        finally:
            try:
                stop_group(client)
            finally:
                stop_group(compositor)


for key in manager.TOOLS:
    try:
        print("Checking", key)
        with package_layout(key):
            manager.operate("install", key, lambda msg: None)
        if key in manager.DESKTOPS or key in manager.WEB_APPS:
            assert not (Path(os.environ["XDG_RUNTIME_DIR"]) / "coding-bin" / key).exists()
            assert manager.launcher(key).read_text() == manager.launcher_text(key)
        if key in manager.WEB_APPS:
            status = manager.status(key)
            assert status["version"] == "web" and not status["automatic"] and not status["size"]
            assert not (manager.ROOT / key / "state.json").exists()
            assert not list((manager.ROOT / key).glob("release-*"))
            manager.operate("remove", key, lambda msg: None)
            assert not manager.launcher(key).exists() and not manager.status(key)["version"]
            print(mode, key, "web shortcut installed and removed")
            continue
        receipt = manager.state(key)
        print(key, receipt["version"], receipt["size"], "verified")
        if key == "t3" or key in manager.DESKTOPS:
            dependencies(key)
        if key in manager.DESKTOPS:
            continue
        cmd = ["t3" if key in manager.T3 else key]
        result = subprocess.run([*cmd, "--version"], capture_output=True, timeout=50,
                                cwd=Path.home(), stdin=subprocess.DEVNULL)
        print(key, mode, result.returncode, result.stdout[:180], result.stderr[:360])
        result.check_returncode()
        if key == "agy":
            assert receipt["version"].encode() in result.stdout + result.stderr, "Unexpected agy --version"
        if key in manager.T3:
            assert "LD_PRELOAD" in manager.environment(key), "Expected private identity fallback"
            runpy.run_path("tools/check-coding-t3.py")["live_pair"](cmd)
        if key == "codex":
            # Match the chat UI's invocation without submitting a prompt.
            subprocess.run(["codex", "exec", "--json", "--ignore-user-config", "--sandbox", "read-only",
                            "-C", str(Path.home()), "--help"], cwd=Path.home(), check=True, timeout=15,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
            command = ["codex", "sandbox", "--", "/bin/pwd"]
            ok = sandbox(command, os.environ, "Codex")
            print(mode, "sandbox available", ok)
            if mode == "chroot":
                probe = ["bwrap", "--unshare-user", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--", "/bin/pwd"]
                print("Private bwrap", subprocess.check_output(["bwrap", "--version"], env=manager.environment(key)))
                assert sandbox(probe, manager.environment(key), "Bubblewrap")
                assert ok, "Restricted Codex command did not complete in native chroot"
                with tempfile.TemporaryDirectory(dir=Path.home()) as project:
                    command = ["codex", "sandbox", "--permission-profile", ":workspace", "--include-managed-config",
                               "--", "/bin/sh", "-ec", "echo verified > check.txt && pwd"]
                    assert sandbox(command, os.environ, "Codex workspace", Path(project))
                    assert (Path(project) / "check.txt").read_text() == "verified\n"
    except Exception:
        traceback.print_exc()
        failed.append((key, mode))
for key in ("t3", "codex", *manager.DESKTOPS):
    if not manager.available_tool(key):
        continue
    if mode == "PRoot" and key == "t3":
        # Production uses the protected local server in PRoot (tested by live_pair).
        continue
    try:
        ready = wayland(key)
        if mode == "chroot" and not ready:
            failed.append((key, mode, "native Wayland"))
    except Exception:
        traceback.print_exc()
        failed.append((key, mode, "Weston probe"))
assert not failed, failed
