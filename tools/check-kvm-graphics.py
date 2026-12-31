#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Private port, GPU fallback, Waypipe round-trip and software display checks."""
import contextlib
import os
from pathlib import Path
import runpy
import socket
import struct
import subprocess as sp
import tempfile
import threading
import time
from unittest.mock import patch

assets = Path(__file__).resolve().parent
if not (assets / "kvm_graphics.py").exists():
    assets = assets.parent / "app/src/main/assets"
gfx = runpy.run_path(str(assets / "kvm_graphics.py"))
configure = gfx["configure"]
relay = gfx["relay"]
sandbox = "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"
base = ["qemu-system-aarch64", "-display", "none", "-accel", "kvm", "-sandbox", sandbox,
        "-device", "virtio-serial-device", "-chardev", "socket,id=rfb,wait=on"]
node = Path("/dev/dri/renderD128")
display = "egl-headless,rendernode=" + str(node)
with tempfile.TemporaryDirectory() as folder:
    run = Path(folder)
    cmd = base.copy()
    assert "disabled" in configure(cmd, run, gpu=False, windows=False) and cmd == base
    with patch.dict(configure.__globals__, render_node=lambda: None):
        assert "no accessible" in configure(cmd, run, windows=False) and cmd == base
    # A paused board can succeed with software EGL. Reject it before enabling
    # the hardware path. A successful probe never changes the guest accelerator.
    for renderer in (b"", b"llvmpipe", b"zink (lavapipe)", b"softpipe"):
        with patch.object(sp, "run", return_value=sp.CompletedProcess([], 0,
                stdout=b"OpenGL renderer string: " + renderer + b"\n")) as probe:
            assert not gfx["preflight"](base[0], sandbox, display, {})
            assert probe.call_count == 1
    with patch.dict(configure.__globals__, render_node=lambda: node), \
            patch.object(Path, "is_file", return_value=True), patch.object(os, "access", return_value=True):
        def check(args, **kwargs):
            if args[0] == "/usr/bin/wflinfo":
                assert kwargs["env"]["WAFFLE_GBM_DEVICE"] == str(node)
                return sp.CompletedProcess(args, 0, stdout=b"OpenGL renderer string: Radeon\n")
            assert display in args and gfx["DEVICE"] in args and sandbox in args and "-S" in args
            assert not {"-kernel", "-drive", "-fsdev", "-chardev"} & set(args)
            if "GALLIUM_DRIVER" in kwargs["env"]:
                raise sp.TimeoutExpired(args, 4)
            return sp.CompletedProcess(args, 0, stdout=b"VM status: paused (prelaunch)\n")
        env = {}
        with patch.object(sp, "run", side_effect=check):
            assert "EGL" in configure(cmd, run, env=env)
        assert env == {} and cmd[cmd.index("-accel") + 1] == "kvm"
        assert cmd.index("socket,id=rfb,wait=on") > cmd.index(f"socket,id=windows,path={run}/windows,server=on,wait=off")
        assert display in cmd and gfx["DEVICE"] in cmd
        assert "virtserialport,chardev=windows,name=org.luminux.windows" in cmd
        with patch.object(sp, "run", side_effect=OSError()):
            cmd = base.copy()
            assert "failed" in configure(cmd, run, windows=False) and cmd == base
    assert not gfx["windows"](contextlib.ExitStack(), run)
    sp.run(["/bin/sh", "-n", assets / "kvm_graphics.sh"], check=True)
    if os.getuid():
        sp.run(["/bin/sh", assets / "kvm_graphics.sh", "session"], check=True,
               env={"XDG_RUNTIME_DIR": folder, "DISPLAY": ":999"}, timeout=6)
        assert not (run / "luminux-windows").exists()
        assert "Wayland unavailable | VNC" in (run / "luminux-graphics").read_text()
print("Checked GL and QEMU preflight, fallback and private device wiring")


def recv(sock, n):
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        assert chunk, "early EOF"
        data.extend(chunk)
    return data


# Exercise the relay's guest side on socket pairs, even where a separate
# filesystem socket cannot be bound. Fragment a header and fill several
# buffer windows in both directions, followed by a close in the same write.
class Listener:
    def __init__(self, stack):
        self.a, self.b = (stack.enter_context(s) for s in socket.socketpair())
        self.pending = []

    def fileno(self):
        return self.a.fileno()

    def accept(self):
        self.a.recv(1)
        return self.pending.pop(0), None

    def open(self, stack):
        local, remote = (stack.enter_context(s) for s in socket.socketpair())
        self.pending.append(remote)
        local.settimeout(5)
        self.b.sendall(b"x")
        return local


with contextlib.ExitStack() as stack:
    listener = Listener(stack)
    wire, guest = (stack.enter_context(s) for s in socket.socketpair())
    wire.settimeout(5)
    thread = threading.Thread(target=relay, args=(guest.fileno(), None, listener), daemon=True)
    thread.start()
    a, b = listener.open(stack), listener.open(stack)
    frame = gfx["HEADER"].pack
    assert recv(wire, 12) == frame(1, 0) + frame(2, 0)
    data = frame(1, 3) + b"abc" + frame(2, 3) + b"xyz"
    wire.sendall(data[:2])
    wire.sendall(data[2:])
    assert recv(a, 3) == b"abc" and recv(b, 3) == b"xyz"
    for i in range(70):
        target, stream = (a, 1) if i % 2 else (b, 2)
        block = bytes([i]) * gfx["CHUNK"]
        target.sendall(block)
        returned = bytearray()
        while len(returned) < len(block):
            key, length = gfx["HEADER"].unpack(recv(wire, 6))
            assert key == stream and 0 < length <= len(block)
            returned.extend(recv(wire, length))
        assert returned == block
        wire.sendall(frame(stream, len(block)) + block)
        assert recv(target, len(block)) == block
    wire.sendall(frame(1, 4) + b"last" + frame(1, gfx["CLOSE"]))
    assert recv(a, 4) == b"last" and not a.recv(1)
    b.close()
    assert recv(wire, 6) == frame(2, gfx["CLOSE"])
    wire.shutdown(socket.SHUT_WR)
    thread.join(3)
    assert not thread.is_alive()
print("Verified fragmented, concurrent and closing virtual Waypipe streams")


def wait_socket(path):
    deadline = time.monotonic() + 3
    while not path.is_socket():
        assert time.monotonic() < deadline, path
        time.sleep(.015)


def unix(scope, path):
    sock = scope.enter_context(socket.socket(socket.AF_UNIX))
    sock.bind(str(path))
    sock.listen(4)
    sock.settimeout(4)
    return sock


def waypipe_check():
    # Use the installed Waypipe on both sides. Exercise the real desktop
    # controller and two concurrent wl_display.sync requests. The fixture
    # socket stands in for Cutefish, the socketpair for virtio serial.
    with contextlib.ExitStack() as scope:
        run = Path(scope.enter_context(tempfile.TemporaryDirectory()))
        scope.enter_context(patch.dict(os.environ, XDG_RUNTIME_DIR=str(run), WAYLAND_DISPLAY="cutefish-0"))
        compositor = unix(scope, run / "cutefish-0")
        server = unix(scope, run / "windows")
        assert gfx["windows"](scope, run)
        wire = scope.enter_context(server.accept()[0])
        # Trixie's Waypipe tests the display once before accepting clients.
        with compositor.accept()[0] as probe:
            probe.settimeout(4)
            assert probe.recv(1) == b""
        listener = unix(scope, run / "way-server")
        thread = threading.Thread(target=relay, args=(wire.fileno(), None, listener), daemon=True)
        thread.start()
        gfx["child"](scope, gfx["waypipe"](run / "way-server", True))
        wait_socket(run / "wayland-luminux")
        for serial in (131, 189):
            sock = scope.enter_context(socket.socket(socket.AF_UNIX))
            sock.settimeout(4)
            sock.connect(str(run / "wayland-luminux"))
            request = struct.pack("=III", 1, 12 << 16, 2)
            sock.sendall(request)
            proxy = scope.enter_context(compositor.accept()[0])
            proxy.settimeout(4)
            assert recv(proxy, 12) == request
            done = struct.pack("=III", 2, 12 << 16, serial)
            proxy.sendall(done + struct.pack("=III", 1, (12 << 16) | 1, 2))
            assert recv(sock, 12) == done
        wire.shutdown(socket.SHUT_WR)
        # The child exits on EOF, closing its end of this private connection.
        thread.join(3)
        assert not thread.is_alive()
    print("Verified real Waypipe per-client display sync over both private relays")


if Path(gfx["WAYPIPE"]).exists():
    waypipe_check()
else:
    assert assets != Path("/tmp"), "CI Store install is missing Waypipe"
    print("Waypipe unavailable outside the Store fixture")
