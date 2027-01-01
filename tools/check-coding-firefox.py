# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real Cutefish Firefox routes on a disposable Debian 13 ARM64 display."""
import contextlib
import http.server
import os
from pathlib import Path
import platform
import runpy
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time

from Xlib import X, display, error, protocol

sys.path.insert(0, "/tmp")
import coding_t3

assert os.geteuid() != 0 and platform.machine() == "aarch64"
if sys.argv[1:2] == ["--fixture"]:
    # Keep production URL validation and the CLI intact. Only this process
    # gets the synthetic provider address, never a real account or AI site.
    import coding_tools
    key, url = sys.argv[2:]
    assert key in coding_tools.CHAT_URLS
    coding_tools.CHAT_URLS[key] = url
    sys.argv = ["/tmp/luminux-browser", "--ai", key]
    runpy.run_path(sys.argv[0], run_name="__main__")
    raise AssertionError("The launcher must return its exit status")

APPS = ("chatgpt", "claude-desktop", "t3")
MODE = os.environ["LUMINUX_PIDS"] + " chroot" if os.getenv("LUMINUX_PIDS") else "PRoot"
NATIVE_ONLY = sys.argv[1:] == ["--wayland-only"] and MODE == "PRoot"
COOKIES = {key: "provider=" + secrets.token_hex(12) for key in APPS}


class Provider(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        key = "t3" if self.path == "/pair" else self.path.removeprefix("/")
        if key not in APPS:
            return self.send_error(404)
        # All providers use one origin and cookie name. A shared profile will
        # either present another app's cookie or lose its own on the next run.
        expected = COOKIES[key] if self.server.restart else None
        self.server.visited.add(key)
        if self.headers.get("Cookie") != expected:
            self.server.failed.add(key)
        body = (f"<title>{self.server.title[key]}</title><script>"
                f"fetch('/proof/{key}', {{method:'POST',body:location.hash}})</script>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if not self.server.restart:
            self.send_header("Set-Cookie", COOKIES[key] + "; Path=/; HttpOnly; Max-Age=600")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        key = self.path.removeprefix("/proof/")
        if key not in APPS:
            return self.send_error(404)
        expected = self.server.fragment if key == "t3" else ""
        received = self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 256))
        if received != expected.encode() or self.headers.get("Cookie") != COOKIES[key]:
            self.server.failed.add(key)
        self.send_response(204)
        self.end_headers()
        self.server.ready.add(key)


def x11_windows(screen, server):
    result = {}
    for window in screen.screen().root.query_tree().children:
        try:
            if window.get_attributes().map_state != X.IsViewable:
                continue
            classes = window.get_wm_class() or ()
            title = window.get_full_property(screen.intern_atom("_NET_WM_NAME"), X.AnyPropertyType)
            for key in APPS:
                if title and server.title[key].encode() in title.value:
                    assert "luminux-coding-" + key in classes, (MODE, key, "unexpected window class")
                    result[key] = window
        except error.BadWindow:
            continue  # The browser may have destroyed a transient startup window.
    return result


def wayland_windows(trace, server):
    # Only the compositor logs protocol data. Never expose browser logs,
    # application URLs or the generated pairing fragment in Actions output.
    wire = os.pread(trace.fileno(), 4 * 1024 * 1024, 0)
    return {key for key in APPS if f'.set_app_id("luminux-coding-{key}")'.encode() in wire
            and b'.set_title("' + server.title[key].encode() in wire}


def stop(proc):
    if proc.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)


def exercise(screen, server, trace=None, *, restart=False):
    server.restart = restart
    server.ready, server.failed, server.visited = set(), set(), set()
    server.fragment = "#token=" + secrets.token_hex(18)
    server.title = {key: "fixture-" + secrets.token_hex(6) for key in APPS}
    origin = f"http://127.0.0.1:{server.server_port}"
    with contextlib.ExitStack() as scope:
        env = dict(os.environ, XDG_CURRENT_DESKTOP="Cutefish", XDG_SESSION_TYPE="x11", GDK_BACKEND="x11")
        if trace is not None:
            backend = dict(os.environ, WAYLAND_DEBUG="server")
            if NATIVE_ONLY:
                # Use the actual desktop's labwc backend. This avoids an
                # X11 compositor dependency in the Wayland-only PRoot test.
                socket = None
                backend.update(WLR_BACKENDS="headless", WLR_HEADLESS_OUTPUTS="1",
                               WLR_RENDERER="pixman", WLR_LIBINPUT_NO_DEVICES="1")
                command = ["labwc"]
            else:
                # Nest Weston on Xvfb for an input seat. Firefox must still
                # use native Wayland with no X11 fallback.
                socket = "fx-" + secrets.token_hex(3)
                command = ["weston", "--backend=x11", "--renderer=pixman",
                           "--shell=kiosk-shell.so", "--socket=" + socket]
            compositor = subprocess.Popen(command, env=backend, start_new_session=True, stdout=trace, stderr=trace)
            scope.callback(stop, compositor)
            for _ in range(100):
                runtime = Path(env["XDG_RUNTIME_DIR"])
                if socket is None:
                    socket = next((p.name for p in runtime.glob("wayland-*") if p.is_socket()), None)
                if socket and (runtime / socket).is_socket():
                    break
                assert compositor.poll() is None, command[0] + " stopped"
                time.sleep(.1)
            else:
                raise AssertionError(command[0] + " socket timeout")
            env.update(WAYLAND_DISPLAY=socket, XDG_SESSION_TYPE="wayland", GDK_BACKEND="wayland")
            env.pop("DISPLAY", None)
        children = {}
        for key in APPS:
            if key == "t3":
                page = coding_t3._handoff(os.environ["XDG_RUNTIME_DIR"], origin + "/pair" + server.fragment)
                scope.callback(page.unlink, missing_ok=True)
                args = ["/tmp/luminux-browser", "--t3", page.as_uri()]
            else:
                args = [__file__, "--fixture", key, origin + "/" + key]
            proc = subprocess.Popen([sys.executable, *args], env=env, start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            scope.callback(stop, proc)
            children[key] = proc
        # Three browser process trees under PRoot share one syscall tracer.
        deadline = time.monotonic() + (120 if MODE == "PRoot" else 45)
        while True:
            found = x11_windows(screen, server) if trace is None else wayland_windows(trace, server)
            assert not server.failed, (MODE, "unexpected cookie or pairing result", server.failed)
            for key, proc in children.items():
                assert proc.poll() is None, (MODE, key, "launcher exited", proc.returncode)
            if set(found) == server.ready == children.keys():
                break
            if time.monotonic() >= deadline:
                # Only report known app IDs. Never log window titles or URLs.
                if trace is not None:
                    wire = os.pread(trace.fileno(), 4 * 1024 * 1024, 0)
                    ids = [key for key in APPS if f'.set_app_id("luminux-coding-{key}")'.encode() in wire]
                else:
                    ids = []
                    for window in screen.screen().root.query_tree().children:
                        with contextlib.suppress(error.BadWindow):
                            if window.get_attributes().map_state != X.IsViewable:
                                continue
                            classes = window.get_wm_class() or ()
                            ids.extend(key for key in APPS if "luminux-coding-" + key in classes)
                raise AssertionError((MODE, "app IDs", ids, "titles", list(found),
                                      "visited", server.visited, "loaded", server.ready))
            time.sleep(.2)
        if trace is not None:
            return
        assert len({w.id for w in found.values()}) == len(APPS)
        # Close as the window manager would. Let Firefox finish writing its profile.
        for window in found.values():
            window.send_event(protocol.event.ClientMessage(
                window=window, client_type=screen.intern_atom("WM_PROTOCOLS"),
                data=(32, [screen.intern_atom("WM_DELETE_WINDOW"), X.CurrentTime, 0, 0, 0])))
        screen.flush()
        for key, proc in children.items():
            assert proc.wait(timeout=15) == 0, (MODE, key, "unclean browser exit")


print(MODE, subprocess.check_output(["firefox-esr", "--version"], text=True).strip())
connection = contextlib.nullcontext() if NATIVE_ONLY else contextlib.closing(display.Display())
with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server, connection as screen:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        if NATIVE_ONLY:
            with tempfile.TemporaryFile() as trace:
                exercise(screen, server, trace)
            print(MODE, "verified three native Wayland app IDs, isolated cookies and T3 pairing")
        else:
            exercise(screen, server)
            print(MODE, "verified distinct ChatGPT, Claude and T3 X11 windows and local pairing")
            with tempfile.TemporaryFile() as trace:
                exercise(screen, server, trace, restart=True)
            print(MODE, "verified all three Wayland app IDs, pairing and separate cookies after Firefox restart")
    finally:
        server.shutdown()
