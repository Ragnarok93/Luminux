#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional VirGL device and private Waypipe transport for the system guest.

The worker only sees the selected render device. The desktop controller owns
the Wayland connection. Neither QEMU nor the guest receives that socket.
"""
import contextlib
import os
from pathlib import Path
import select
import signal
import socket
import stat
import struct
import subprocess as sp
import sys
import time

DEVICE = "virtio-gpu-gl-device"
NODES = (Path("/dev/dri/renderD128"), Path("/dev/dri/renderD129"))
WAYPIPE = "/usr/bin/waypipe"
ZINK = {"VK_DRIVER_FILES": "/tmp/guest-vk.json", "VK_ICD_FILENAMES": "/tmp/guest-vk.json",
        "MESA_LOADER_DRIVER_OVERRIDE": "zink", "GALLIUM_DRIVER": "zink", "NODEVICE_SELECT": "1"}


def render_node():
    for node in NODES:
        try:
            info = node.lstat()
            if (stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == 226
                    and os.minor(info.st_rdev) in (128, 129) and os.access(node, os.R_OK | os.W_OK)):
                return node
        except OSError:
            pass
    return None


def preflight(qemu, sandbox, display, extra):
    # Instantiate the actual EGL backend and GPU with the worker's sandbox.
    # A paused, diskless board needs neither the KVM handle nor a guest kernel.
    args = [qemu, "-nodefaults", "-no-user-config", "-machine", "virt", "-accel", "tcg",
            "-cpu", "max", "-S", "-sandbox", sandbox, "-display", display,
            "-device", DEVICE, "-serial", "none", "-monitor", "stdio"]
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C", **extra}
    try:
        # EGL can fall back to llvmpipe even for an invalid GBM device.
        # Require an actual non-software GL context on the selected node.
        probe = sp.run(["/usr/bin/wflinfo", "-p", "gbm", "-a", "gl"],
                       env=dict(env, WAFFLE_GBM_DEVICE=display.split("=", 1)[1]),
                       stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=3)
        renderer = next((line.split(b": ", 1)[1].strip() for line in probe.stdout.splitlines()
                         if line.startswith(b"OpenGL renderer string: ")), b"")
        if probe.returncode or not renderer or any(name in renderer.lower() for name in
                (b"llvmpipe", b"softpipe", b"swrast", b"lavapipe", b"swiftshader", b"software")):
            return False
        result = sp.run(args, env=env,
                        input=b"info status\nquit\n", stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=4)
        return result.returncode == 0 and b"VM status:" in result.stdout
    except (OSError, sp.TimeoutExpired):
        return False


def configure(cmd, run, *, gpu=True, windows=True, env=None):
    """Mutate the worker's fixed QEMU command and environment before launch."""
    if windows and os.access(WAYPIPE, os.X_OK):
        path = run / "windows"
        path.unlink(missing_ok=True)
        # RFB deliberately blocks QEMU until the viewer attaches. Create the
        # optional socket first so the controller can connect in either order.
        at = cmd.index("-chardev")
        cmd[at:at] = ["-chardev", f"socket,id=windows,path={path},server=on,wait=off"]
        cmd.extend(["-device", "virtserialport,chardev=windows,name=org.luminux.windows"])
    if not gpu:
        return "Software · virtual GPU disabled"
    node = render_node()
    if not node:
        return "Software · no accessible DRM render node"
    display = "egl-headless,rendernode=" + str(node)
    sandbox = cmd[cmd.index("-sandbox") + 1]
    choices = [ZINK, {}] if env is not None and Path(ZINK["VK_DRIVER_FILES"]).is_file() else [{}]
    for extra in choices:
        if preflight(cmd[0], sandbox, display, extra):
            cmd[cmd.index("-display") + 1] = display
            cmd.extend(["-device", DEVICE])
            if extra:
                env.update(extra)
            return "VirGL device · " + ("Zink" if extra else "EGL") + " · " + node.name
    return "Software · no hardware GL context or QEMU VirGL initialization failed"


# Waypipe opens a stream per client. A virtio console port is a byte stream,
# with neither message boundaries nor Unix fd passing. Only multiplex opaque
# Waypipe bytes here. Waypipe owns all Wayland protocol and buffer handling.
HEADER = struct.Struct("!IH")  # stream id, payload length or OPEN/CLOSE
OPEN, CLOSE = 0, 65535
CHUNK = 32768
LIMIT = 1024 * 1024
MAX_CLIENTS = 16


def relay(wire, endpoint, listener=None):
    """Only the guest side accepts streams. The host has one fixed endpoint."""
    os.set_blocking(wire, False)
    clients = {}
    pending = {}
    closing = set()
    incoming, outgoing = bytearray(), bytearray()
    latest = 0

    def add(key, sock):
        sock.setblocking(False)
        clients[key] = sock
        pending[key] = bytearray()

    def drop(key, notify=True):
        clients.pop(key).close()
        del pending[key]
        closing.discard(key)
        if notify:
            outgoing.extend(HEADER.pack(key, CLOSE))

    try:
        while True:
            # Apply backpressure in each direction independently. Bound both
            # wire queues even if a program stops reading or stalls mid-frame.
            readers, writers = [], []
            if sum(map(len, pending.values())) < LIMIT:
                readers.append(wire)
            if len(outgoing) < LIMIT:
                readers.extend(sock for key, sock in clients.items() if key not in closing)
                if listener is not None and len(clients) < MAX_CLIENTS:
                    readers.append(listener)
            if outgoing:
                writers.append(wire)
            writers.extend(sock for key, sock in clients.items() if pending[key])
            r, w, _ = select.select(readers, writers, [])
            if wire in w:
                with contextlib.suppress(BlockingIOError):
                    del outgoing[:os.write(wire, outgoing)]
            if listener is not None and listener in r:
                latest += 1
                add(latest, listener.accept()[0])
                outgoing.extend(HEADER.pack(latest, OPEN))
            for key, sock in list(clients.items()):
                try:
                    if sock in w:
                        data = pending[key]
                        del data[:sock.send(data)]
                        if not data and key in closing:
                            drop(key, False)
                            continue
                    if sock in r:
                        data = sock.recv(CHUNK)
                        if not data:
                            drop(key)
                            continue
                        outgoing.extend(HEADER.pack(key, len(data)))
                        outgoing.extend(data)
                except BlockingIOError:
                    pass
                except OSError:
                    drop(key)
            if wire not in r:
                continue
            try:
                chunk = os.read(wire, CHUNK)
            except BlockingIOError:
                continue
            if not chunk:
                return
            incoming.extend(chunk)
            while len(incoming) >= HEADER.size:
                key, n = HEADER.unpack_from(incoming)
                if not key or (n > CHUNK and n != CLOSE):
                    raise ValueError("Invalid Waypipe frame")
                end = HEADER.size + (0 if n == CLOSE else n)
                if len(incoming) < end:
                    break
                if n == OPEN:
                    if listener is not None or key <= latest or len(clients) >= MAX_CLIENTS:
                        raise ValueError("Invalid Waypipe stream")
                    latest = key
                    # A missing local Waypipe client terminates the bridge.
                    # Never follow a path or address from the other end.
                    # The only TCP variant is selected locally for T3. Neither
                    # a virtual port nor a connection frame supplies an address.
                    if isinstance(endpoint, tuple):
                        if endpoint[0] != "127.0.0.1" or not 1024 <= endpoint[1] <= 65535:
                            raise ValueError("Invalid local endpoint")
                        s = socket.socket(socket.AF_INET)
                    else:
                        s = socket.socket(socket.AF_UNIX)
                    try:
                        s.settimeout(1)
                        s.connect(endpoint if isinstance(endpoint, tuple) else str(endpoint))
                        add(key, s)
                    except OSError:
                        s.close()
                        raise
                elif key in pending and key not in closing:
                    # A close can race the other side's last write.
                    if n != CLOSE:
                        pending[key].extend(incoming[HEADER.size:end])
                    elif pending[key]:
                        closing.add(key)
                    else:
                        drop(key, False)
                del incoming[:end]
    finally:
        for sock in clients.values():
            sock.close()


def stop(proc):
    # Each child owns a new session, including Waypipe's per-client helpers.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=1)
    except sp.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def child(scope, args, **kwargs):
    proc = sp.Popen(args, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                    start_new_session=True, **kwargs)
    scope.callback(stop, proc)
    return proc


def waypipe(path, server=False):
    args = [WAYPIPE, "--threads", "2", "--socket", str(path)]
    node = render_node()
    # The nested Cutefish compositor supports shared memory only. Waypipe
    # still transports individual surfaces through that compositor.
    if node and (server or os.getenv("WAYLAND_DISPLAY") != "cutefish-0"):
        args.extend(["--drm-node", str(node)])
    else:
        args.append("--no-gpu")
    if server:
        return args + ["--display", "wayland-luminux", "server", "--", "/usr/bin/sleep", "infinity"]
    return args + ["client"]


def windows(scope, run):
    """Start the desktop side. Missing components leave RFB usable."""
    if not os.getenv("XDG_RUNTIME_DIR") or not os.getenv("WAYLAND_DISPLAY"):
        return False
    endpoint = run / "way-client"
    try:
        display = Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]
        if not display.is_socket() or not (run / "windows").is_socket():
            return False
        with socket.socket(socket.AF_UNIX) as wire, contextlib.ExitStack() as setup:
            wire.settimeout(1)
            wire.connect(str(run / "windows"))
            _, uid, _ = struct.unpack("iII", wire.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.geteuid():
                return False
            endpoint.unlink(missing_ok=True)
            fd = wire.fileno()
            client = child(setup, ["/usr/bin/python3", "-I", __file__, "host", str(fd), str(endpoint)],
                           pass_fds=(fd,))
            end = time.monotonic() + 2
            while not endpoint.is_socket():
                if client.poll() is not None or time.monotonic() >= end:
                    return False
                time.sleep(.025)
            scope.enter_context(setup.pop_all())
            return True
    except OSError:
        return False


def host(wire, endpoint):
    # Own the Waypipe process here so QEMU's socket closing also tears down
    # forwarded clients if the controller dies without unwinding its stack.
    with contextlib.ExitStack() as scope:
        scope.callback(endpoint.unlink, missing_ok=True)
        child(scope, waypipe(endpoint))
        relay(wire, endpoint)


def guest(port):
    directory = Path(os.environ["XDG_RUNTIME_DIR"])
    endpoint = directory / "way-server"
    marker = directory / "luminux-windows"
    with contextlib.ExitStack() as scope:
        wire = os.open(port, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        scope.callback(os.close, wire)
        if not stat.S_ISCHR(os.fstat(wire).st_mode):
            raise ValueError()
        endpoint.unlink(missing_ok=True)
        scope.callback(endpoint.unlink, missing_ok=True)
        scope.callback(marker.unlink, missing_ok=True)
        listener = scope.enter_context(socket.socket(socket.AF_UNIX))
        listener.bind(str(endpoint))
        listener.listen(MAX_CLIENTS)
        child(scope, waypipe(endpoint, True))
        relay(wire, None, listener)


if __name__ == "__main__":
    os.umask(0o077)
    if os.geteuid() == 0:
        sys.exit(64)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if len(sys.argv) == 4 and sys.argv[1] == "host":
        host(int(sys.argv[2]), Path(sys.argv[3]))
    elif len(sys.argv) == 3 and sys.argv[1] == "guest":
        guest(sys.argv[2])
    else:
        sys.exit(64)
