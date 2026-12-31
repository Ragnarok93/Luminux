#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""One explicitly approved, unprivileged ARM64 guest per desktop."""
import contextlib
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import runpy
import secrets
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = Path("/opt/luminux-cutefish/kvm/current")
RUN = Path("/tmp/luminux-kvm")
STATUS = Path("/tmp/luminux-kvm.status")
MARKER = Path("/tmp/luminux-kvm.request")
STOP = Path("/tmp/luminux-kvm.stop")
GUEST = Path("/usr/bin/qemu-system-aarch64")
MAX = 32768
SYSTEM = re.compile(r"system-([012])-([01])-([01])(?:/(codex|chatgpt|claude-desktop|freebuff-desktop|antigravity))?")


def component(name):
    return runpy.run_path(str(Path(__file__).parent / (name + ".py")))


def kvm_fd():
    # The executable started by Android has verified the device before
    # and after dropping privileges. Inherit only into the actual VM.
    fd = int(os.environ["LUMINUX_KVM_FD"])
    os.set_inheritable(fd, False)
    st = os.fstat(fd)
    if fd < 3 or not stat.S_ISCHR(st.st_mode) or st.st_rdev != os.makedev(10, 232):
        raise PermissionError()
    return fd


def configure_device(cmd, fd):
    cmd[cmd.index("-accel")+1] = "kvm,device=/dev/fdset/1"
    cmd.extend(["-add-fd", f"fd={fd},set=1,opaque=luminux-kvm"])


def system_options(cmd, state, profile, windows, render, env):
    api = component("kvm_workspace")
    api["check_disk"](state)
    cmd[cmd.index("-append")+1] += " luminux.system=1 net.ifnames=0 systemd.getty_auto=0"
    cmd.extend(["-drive", f"file=/proc/self/fd/{state},if=none,id=state,format=raw,cache=writeback,discard=unmap,detect-zeroes=unmap,werror=report",
                "-device", "virtio-blk-device,drive=state,serial=luminux-state"])
    return component("kvm_graphics")["configure"](cmd, RUN, gpu=render, windows=windows, env=env)



def launch(url, app=""):
    # Never pass a live authorization request in argv or the environment.
    if os.getuid() == 0 or os.getenv("LUMINUX_KVM") != "1" or len(url) > 8192 or not url.isascii():
        return False
    env = {key: os.environ[key] for key in ("HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "LANG",
           "QT_QPA_PLATFORM", "LUMINUX_KVM") if key in os.environ}
    env["PATH"] = "/usr/bin:/bin"
    try:
        args = ["--app", app] if app else ["--open"]
        proc = subprocess.Popen(["/usr/bin/python3", "-I", "/tmp/kvm_session.py", *args],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=env, start_new_session=True)
        with proc.stdin:
            proc.stdin.write(url.encode("ascii"))
        return True
    except OSError:
        return False


def check_home(fd):
    info = os.fstat(fd)
    if (fd < 3 or not stat.S_ISDIR(info.st_mode) or not info.st_nlink or os.geteuid() < 10000
            or info.st_uid != os.geteuid() or info.st_gid != os.getegid() or info.st_gid != info.st_uid):
        raise PermissionError("Home is unavailable")


def send_home(sock):
    # Run in Cutefish's mount namespace. On external storage this is the
    # existing authenticated FUSE mount, never its empty backing directory.
    peer(sock)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open("/home", flags)
    try:
        home = os.open("luminux", flags, dir_fd=parent)
        try:
            check_home(home)
            if socket.send_fds(sock, [b"H"], [home]) != 1:
                raise ConnectionError()
        finally:
            os.close(home)
    finally:
        os.close(parent)


def receive_home(sock):
    # The privileged helper has already dropped root and masked /home.
    # No path or mount operation is accepted over this socket.
    peer(sock)
    sock.settimeout(20)
    data, fds, flags, _ = socket.recv_fds(sock, 2, 2, socket.MSG_CMSG_CLOEXEC)
    try:
        if data != b"H" or flags & socket.MSG_CTRUNC or len(fds) != 1:
            raise PermissionError()
        check_home(fds[0])
        return fds.pop()
    finally:
        for fd in fds:
            os.close(fd)


def qemu_command(payload=None, *, home_fd):
    # Exactly one directory export. No TCG fallback, TAP, QMP or TCP listeners.
    check_home(home_fd)
    cmd = [str(GUEST), "-no-user-config", "-nodefaults", "-machine", "virt,highmem=off,gic-version=host",
           "-accel", "kvm", "-cpu", "host", "-smp", "2", "-m", "1536M", "-no-reboot",
           "-display", "none", "-serial", "stdio", "-monitor", "none",
           "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
           "-kernel", str(ROOT / "Image"), "-initrd", str(ROOT / "initrd.gz"),
           "-append", f"console=ttyAMA0 panic=1 reboot=t luminux.uid={os.geteuid()}",
           "-fsdev", f"local,id=home,path=/proc/self/fd/{home_fd},security_model=none,multidevs=forbid,writeout=immediate",
           "-device", "virtio-9p-device,fsdev=home,mount_tag=luminux-home",
           "-drive", f"file={ROOT}/root.sqfs,if=none,id=root,format=raw,readonly=on",
           "-device", "virtio-blk-device,drive=root,serial=luminux-root", "-device", "virtio-rng-device",
           "-netdev", "user,id=nat,ipv6=off", "-device", "virtio-net-device,netdev=nat",
           "-device", "virtio-serial-device"]
    if payload is not None:
        cmd.extend(["-drive", f"file=/proc/self/fd/{payload},if=none,id=program,format=raw,readonly=on",
                    "-device", "virtio-blk-device,drive=program,serial=luminux-program"])
    for name in ("control", "t3", "rfb"):
        # The display bridge must have a peer before the guest boots.
        wait = "on" if name == "rfb" else "off"
        cmd.extend(["-chardev", f"socket,id={name},path={RUN}/{name},server=on,wait={wait}",
                    "-device", f"virtserialport,chardev={name},name=org.luminux.{name}"])
    return cmd


def installed():
    return GUEST.is_file() and all((ROOT / name).is_file() for name in ("Image", "initrd.gz", "root.sqfs", "home-v1", "integrated-v1"))


def peer(sock):
    _, uid, _ = struct.unpack("iII", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != os.geteuid():
        raise PermissionError()
    sock.settimeout(3)
    return sock


def connect(name):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(2)
    try:
        s.connect(str(RUN / name))
        return peer(s)
    except Exception:
        s.close()
        raise


def listen(name):
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(RUN / name))
    s.listen(4)
    return s


def finish(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def private_directory():
    st = RUN.lstat()
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


def disk_handoff(lease):
    data, fds, flags, _ = socket.recv_fds(lease, 4, 2, socket.MSG_CMSG_CLOEXEC)
    try:
        if (len(data) != 3 or data[:1] != b"D" or flags & socket.MSG_CTRUNC or
                len(fds) != 1 or data[1] > 2 or data[2] > 1):
            raise ValueError("Malformed workspace handshake")
        return fds.pop(), data[1], bool(data[2])
    finally:
        for fd in fds:
            os.close(fd)


def worker():
    # Only this branch runs in the extra chroot with the KVM device.
    # The controller supplies a directory handle, never QEMU options.
    if not private_directory() or not installed():
        return 1
    with contextlib.ExitStack() as stack:
        accelerator = kvm_fd()
        stack.callback(os.close, accelerator)
        lease = stack.enter_context(connect("guard"))
        home = receive_home(lease)
        stack.callback(os.close, home)
        payload = None
        try:
            payload = os.open(RUN / "app.sqfs", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            pass
        if payload is not None:
            stack.callback(os.close, payload)
            st = os.fstat(payload)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1
                    or not 0 < st.st_size <= 2048 * 1024**2):
                return 1
        extra = [home, accelerator]
        cmd = qemu_command(payload, home_fd=home)
        env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"}
        mode = os.environ["LUMINUX_VM"]
        if payload is not None:
            extra.append(payload)
        state = None
        if mode in ("system", "render"):
            state, profile, windows = disk_handoff(lease)
            stack.callback(os.close, state)
            extra.append(state)
            reason = system_options(cmd, state, profile, windows, mode == "render", env)
        else:
            cmd[cmd.index("-append")+1] += " luminux.integrated=1"
            reason = component("kvm_graphics")["configure"](cmd, RUN, env=env)
        configure_device(cmd, accelerator)
        # ARM's scratch vCPU probe in QEMU 10 opens /dev/kvm a second
        # time, ignoring the configured accelerator fdset. Only this child
        # may duplicate the already-approved handle for that exact open.
        env.update(LD_PRELOAD="/tmp/coding-runtime/kvm-device.so", LUMINUX_KVM_FD=str(accelerator))
        try:
            control = stack.enter_context(component("kvm_resources")["Governor"](cmd, extra, accelerator, state))
        except OSError as exc:
            lease.sendall(b"!memory\n" if exc.errno == errno.ENOMEM else b"!space\n")
            return 1
        # No externally accessible monitor or guest-controlled arguments.
        # Drain diagnostics continuously. Only an allowlisted reason ever
        # crosses into the desktop. Console text may contain private data.
        with subprocess.Popen(cmd, pass_fds=extra, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env) as proc:
            control.started(proc.pid)
            phase = "accelerator"
            booted = False
            tail = b""
            try:
                lease.sendall(f"{control.cpus} CPUs · {control.ceiling} MiB · {reason}\n".encode())
                stream = proc.stdout.fileno()
                while True:
                    readers = [lease] + ([stream] if stream is not None else [])
                    ready = select.select(readers, [], [], .25)[0]
                    if lease in ready:
                        return 0
                    if stream in ready:
                        data = os.read(stream, 16384)
                        if not data:
                            stream = None
                        else:
                            tail = tail + data
                            booted |= b"LUMINUX_GUEST_KERNEL" in tail
                            phase = boot_phase(phase, tail)
                            tail = tail[-128:]
                    if proc.poll() is not None and stream is None:
                        lease.sendall(("!" + ("killed" if proc.returncode == -9 else phase) + "\n").encode())
                        return int(bool(proc.returncode))
                    # QEMU announces QMP before servicing commands. A slow
                    # board setup must not time out tuning for the whole run.
                    if booted:
                        control.tick()
            finally:
                finish(proc)


PHASES = {
    "accelerator": "The KVM worker stopped before Linux started. Check KVM access for this installation.",
    "kernel": "The guest kernel stopped while loading drivers or mounting its image. Rebuild App compatibility.",
    "home": "Couldn’t share your active Home. Check the storage connection and restart Cutefish.",
    "network": "The guest couldn’t prepare its private network or user session.",
    "display": "The app display couldn’t connect. Check the installed display packages.",
    "sandbox": "Chromium couldn’t verify its renderer sandbox. No sign-in was sent.",
    "memory": "There isn’t enough available memory. Close unused apps and retry.",
    "space": "Internal storage is low. Free space before reopening the workspace.",
    "killed": "The system stopped the app process. Close unused apps and retry.",
    "graphics": "The virtual display device failed to start. Check your graphics driver.",
    "qemu": "QEMU couldn’t initialize the guest devices. Rebuild App compatibility and retry.",
}


def boot_phase(previous, data):
    # Use the last recognized milestone in this bounded chunk.
    marks = {b"LUMINUX_GUEST_KERNEL": "kernel", b"LUMINUX_GUEST_ROOT": "home",
             b"LUMINUX_GUEST_HOME": "network", b"LUMINUX_GUEST_NAMESPACES": "display",
             b"LUMINUX_GUEST_X11": "sandbox", b"Cannot allocate memory": "memory",
             b"No space left on device": "space", b"failed to initialize kvm": "accelerator",
             b"failed to initialize KVM": "accelerator", b"egl: eglInitialize failed": "graphics",
             b"Failed to retrieve host CPU features": "accelerator",
             b"qemu-system-aarch64: -": "qemu"}
    last, name = max((data.rfind(marker), name) for marker, name in marks.items())
    return name if last >= 0 else previous


def send(sock, data):
    wire = (json.dumps(data, separators=(",", ":")) + "\n").encode("ascii")
    if len(wire) > MAX:
        raise ValueError()
    sock.sendall(wire)


class Lines:
    def __init__(self):
        self.buf = bytearray()

    def read(self, channel):
        chunk = channel.recv(8192)
        if not chunk:
            raise ConnectionError()
        self.buf.extend(chunk)
        if len(self.buf) > MAX:
            raise ValueError()
        while b"\n" in self.buf:
            line, _, self.buf = self.buf.partition(b"\n")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError()
            yield value


class Bridge:
    """No guest-chosen destinations. Keep only one short-lived login grant."""
    def __init__(self, browser):
        self.browser = browser
        self.pending = None

    def request(self, url):
        req = {"op": "open" if url else "show", "id": secrets.token_hex(16)}
        if not url:
            return req
        if (not url.isascii() or len(url) > 8192 or not url.startswith("https://")
                or not self.browser["valid_login"](url)):
            raise ValueError()
        req["url"] = url
        if self.browser["auth_candidate"](url):
            expected = self.browser["recovery_request"](url)
            if expected:
                if self.pending and time.monotonic() < self.pending[-1]:
                    raise BlockingIOError()
                host, port, path, _ = expected
                # Limit grants to the provider's documented local paths.
                domain = urlsplit(url).hostname
                if (domain == "auth.openai.com" and path != "/auth/callback"
                        or domain and "claude" in domain and path != "/callback"):
                    raise ValueError()
                req["callback"] = f"http://{host}:{port}{path}"
                self.pending = (req["id"], expected, req["callback"], time.monotonic() + 180)
        return req

    def result(self, message):
        key, query = message.get("id"), message.get("query")
        if not self.pending or self.pending[0] != key or not isinstance(query, str):
            return False
        _, expected, endpoint, deadline = self.pending
        self.pending = None
        if len(query) > 16384 or time.monotonic() >= deadline:
            return False
        path = self.browser["_recovery_path"](expected, endpoint + "?" + query)
        return bool(path and self.browser["_send_local_return"](expected, path, deadline))


class LaunchError(Exception):
    pass


def wait_for_worker(server, marker=MARKER):
    deadline = time.monotonic() + 100
    STATUS.unlink(missing_ok=True)
    fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    try:
        while time.monotonic() < deadline:
            if select.select([server], [], [], .2)[0]:
                return peer(server.accept()[0])
            if STATUS.exists():
                with os.fdopen(os.open(STATUS, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                    state = stream.read(20)
                raise LaunchError({b"cancelled":"cancelled", b"unavailable":"unavailable",
                                   b"busy":"busy"}.get(state, "start"))
        raise LaunchError("timeout")
    finally:
        marker.unlink(missing_ok=True)


def stopped(lease):
    with contextlib.suppress(OSError):
        data = lease.recv(64).decode("ascii", "ignore").strip()
        if data.startswith("!") and data[1:] in PHASES:
            raise LaunchError(data[1:])
    raise LaunchError("worker")


def attach(lease):
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        if select.select([lease], [], [], .05)[0]:
            stopped(lease)
        if (RUN / "rfb").is_socket():
            try:
                return connect("control")
            except OSError:
                pass
    raise LaunchError("qemu")


def confirm_access():
    # Consent is scoped to this installation and this image. A rebuild
    # replaces the directory, so an old choice cannot enable a new image.
    consent = ROOT / "shared-access"
    if consent.is_file():
        return
    from PyQt6.QtWidgets import QApplication, QMessageBox
    qt = QApplication.instance() or QApplication(["app-compatibility"])
    ask = QMessageBox(QMessageBox.Icon.Question, "Allow apps to share Cutefish Home?",
        "Compatible apps can read and change all files in Home, including private keys. "
        "Only open apps you trust. Windows can use the clipboard and graphics processor.\n\n"
        "Luminux will start these apps automatically using the existing chroot permission. "
        "Rebuilding App compatibility resets this choice.",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    ask.setDefaultButton(QMessageBox.StandardButton.Cancel)
    if ask.exec() != QMessageBox.StandardButton.Yes:
        raise LaunchError("cancelled")
    consent.touch(mode=0o600, exist_ok=False)


def shutdown(guest, lease):
    # The guard connection keeps the worker and the Home export alive
    # until the guest has stopped writers, synced and powered off.
    with contextlib.suppress(OSError):
        send(guest, {"op": "stop"})
        select.select([lease], [], [], 30)


def session(first, app):
    # Called from a normal desktop process. Only the guard connection keeps
    # QEMU alive. The guest never receives the controller or Wayland socket.
    browser = runpy.run_path("/tmp/luminux-browser")
    bridge = Bridge(browser)
    with contextlib.ExitStack() as scope:
        guard = scope.enter_context(listen("guard"))
        system = SYSTEM.fullmatch(app)
        marker = MARKER
        if system:
            profile, gpu, windows = map(int, system.groups()[:3])
            marker = MARKER.with_name("luminux-kvm-render.request" if gpu else "luminux-kvm-system.request")
            try:
                state = scope.enter_context(component("kvm_workspace")["disk"]())
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                raise LaunchError("disk") from exc
        lease = scope.enter_context(wait_for_worker(guard, marker))
        try:
            send_home(lease)
            if system:
                if socket.send_fds(lease, [bytes((68, profile, windows))], [state]) != 3:
                    raise ConnectionError()
        except OSError as exc:
            raise LaunchError("home") from exc
        lease.settimeout(45)
        with lease.makefile("rb", buffering=0) as response:
            reason = response.readline(250)
        if reason.startswith(b"!") and reason[1:].strip().decode("ascii", "ignore") in PHASES:
            raise LaunchError(reason[1:].strip().decode("ascii"))
        if not reason.endswith(b"\n"):
            raise LaunchError("worker")
        guest = scope.enter_context(attach(lease))
        t3 = component("kvm_t3")["Host"](scope, RUN, connect)

        def request(url):
            if url.startswith("http://127.0.0.1:"):
                try:
                    t3.request(url)
                except (ValueError, OSError) as exc:
                    raise LaunchError("t3") from exc
                return {"op": "t3", "id": secrets.token_hex(16), "url": url}
            return bridge.request(url)

        env = {k: os.environ[k] for k in ("HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "LANG") if k in os.environ}
        env.update(GDK_BACKEND="wayland", PATH="/usr/bin:/bin")
        if system:
            env["LUMINUX_SYSTEM_VIEW"] = "1"
        else:
            labels = {"chatgpt":"ChatGPT", "claude-desktop":"Claude Desktop", "freebuff-desktop":"Freebuff",
                      "codex":"Codex", "codex-gui":"Codex", "antigravity":"Antigravity"}
            env["LUMINUX_APP_TITLE"] = labels.get(app, "T3 Code" if first.startswith("http:") else "Chromium")
        env["LUMINUX_GRAPHICS_STATUS"] = reason.decode("utf-8").strip()
        if not system or windows:
            component("kvm_graphics")["windows"](scope, RUN)
        viewer = scope.enter_context(subprocess.Popen(["/usr/bin/python3", "-I", "/tmp/kvm_viewer.py",
                          str(RUN / "rfb")], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL))
        scope.callback(finish, viewer)
        scope.callback(shutdown, guest, lease)
        launched = time.monotonic()
        elapsed = 0
        measuring = None
        lines = Lines()
        deadline = time.monotonic() + (1200 if system else 145)
        queue = None
        while not os.path.lexists(STOP):
            if viewer.poll() is not None:
                if viewer.returncode:
                    raise LaunchError("display")
                return
            if not queue and time.monotonic() > deadline:
                raise LaunchError("system" if system else "startup")
            active = select.select([guest, lease, viewer.stdout] + ([queue] if queue else []), [], [], .3)[0]
            if lease in active:
                stopped(lease)
            if viewer.stdout in active:
                for command in os.read(viewer.stdout.fileno(), 512).splitlines():
                    if command == b"bench" and system and queue and not measuring:
                        measuring = time.monotonic()
                        send(guest, {"op": "bench", "id": secrets.token_hex(16)})
                    if command in (b"terminal", b"tab", b"apps") and queue:
                        send(guest, {"op": command.decode(), "id": secrets.token_hex(16)})
            if guest in active:
                for message in lines.read(guest):
                    event = message.get("event")
                    if event == "measure" and measuring and system:
                        measuring = None
                        # Only bounded integer timings pass into the host UI.
                        values = message.get("values")
                        try:
                            component("kvm_bench")["report"]([1]*3, values, elapsed)
                        except ValueError:
                            values = []
                        viewer.stdin.write(json.dumps({"values":values, "boot":elapsed}).encode("ascii") + b"\n")
                        viewer.stdin.flush()
                    elif event == "stage" and system:
                        stage = message.get("stage")
                        if stage not in ("installing", "starting", "desktop"):
                            raise LaunchError("system")
                        viewer.stdin.write(stage.encode("ascii") + b"\n")
                        viewer.stdin.flush()
                    elif event == "ready" and not queue:
                        elapsed = time.monotonic()-launched
                        if system:
                            viewer.stdin.write(b"ready\n")
                            viewer.stdin.flush()
                            send(guest, {"op":"apps", "id":secrets.token_hex(16)})
                            if system[4]:
                                send(guest, {"op":"app", "key":system[4], "id":secrets.token_hex(16)})
                        else:
                            direct = message.get("wayland") is True and app != "codex"
                            viewer.stdin.write(b"direct\n" if direct else b"embedded\n")
                            viewer.stdin.flush()
                            if app:
                                send(guest, {"op":"app", "key":app, "id":secrets.token_hex(16)})
                            else:
                                send(guest, request(first))
                        first = None
                        queue = scope.enter_context(listen("tabs"))
                    elif event == "return" and queue:
                        ok = bridge.result(message)
                        send(guest, {"op": "result", "id": message.get("id"), "ok": ok})
                        # The guest returns an explicit result page. A failed
                        # redirect must never discard other tabs or terminal work.
                    elif event == "idle" and not system:
                        return
                    elif event == "t3-failed":
                        if not system and not app:
                            raise LaunchError("t3")
                        subprocess.Popen(["/usr/bin/python3", "-I", "/tmp/kvm_session.py", "--t3-error"])
                    elif event == "app-failed":
                        subprocess.Popen(["/usr/bin/python3", "-I", "/tmp/kvm_session.py", "--app-error"])
                    elif event == "failed":
                        if bridge.pending and bridge.pending[0] == message.get("id"):
                            bridge.pending = None
                        subprocess.Popen(["/usr/bin/python3", "-I", "/tmp/kvm_session.py", "--port-error"])
                    elif event != "opened":
                        raise LaunchError("sandbox")
            if queue and queue in active:
                with queue.accept()[0] as client:
                    try:
                        peer(client)
                        with client.makefile("rb") as stream:
                            line = stream.readline(8194)
                        if not line.endswith(b"\n"):
                            continue
                        send(guest, request(line[:-1].decode("ascii")))
                        if system or not direct:
                            viewer.send_signal(signal.SIGUSR1)
                        client.sendall(b"Y")
                    except LaunchError:
                        with contextlib.suppress(OSError):
                            client.sendall(b"T")
                    except (OSError, ValueError):
                        continue


def show(url, app):
    RUN.mkdir(mode=0o700, exist_ok=True)
    if not private_directory():
        raise PermissionError()
    with os.fdopen(os.open(RUN / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if app:
                raise LaunchError("active")
            try:
                with connect("tabs") as client:
                    client.sendall(url.encode("ascii") + b"\n")
                    answer = client.recv(1)
                    if answer == b"Y":
                        return
                    if answer == b"T":
                        raise LaunchError("t3")
            except OSError:
                pass
            raise LaunchError("busy")
        confirm_access()
        for name in ("control", "rfb", "guard", "tabs", "t3", "t3-active", "windows"):
            (RUN / name).unlink(missing_ok=True)
        disk = RUN / "app.sqfs"
        disk.unlink(missing_ok=True)
        try:
            system = SYSTEM.fullmatch(app)
            payload = system[4] if system else app
            if payload:
                prepare_app(payload, disk)
            session(url, app)
        finally:
            disk.unlink(missing_ok=True)


def prepare_app(key, disk):
    # The running copy remains stable while the host Store updates Home.
    from PyQt6.QtCore import QThread, Qt
    from PyQt6.QtWidgets import QApplication, QProgressDialog
    sys.path.insert(0, "/tmp")
    import kvm_payload
    qt = QApplication.instance() or QApplication(["kvm-browser"])
    if key == "codex-gui":
        key = "codex"
    title = kvm_payload.available().get(key)
    if not title:
        raise LaunchError("package")

    class Pack(QThread):
        success = False

        def run(self):
            try:
                kvm_payload.build(key, disk)
                self.success = True
            except Exception:
                pass

    wait = QProgressDialog("Preparing a read-only copy of " + title + "…", "", 0, 0)
    wait.setWindowTitle(title)
    wait.setFixedWidth(420)
    wait.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    wait.setCancelButton(None)
    pack = Pack()
    pack.finished.connect(wait.accept)
    pack.start()
    wait.exec()
    pack.wait()
    if not pack.success:
        raise LaunchError("package")


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() == 0:
        return 64
    if sys.argv[1:] == ["--worker"]:
        return worker()
    key = sys.argv[2] if len(sys.argv) == 3 and sys.argv[1] == "--app" else ""
    if os.getenv("LUMINUX_KVM") != "1" or (not key and sys.argv[1:] not in ([], ["--open"], ["--port-error"], ["--app-error"], ["--t3-error"])):
        return 64
    try:
        if sys.argv[1:] == ["--t3-error"]:
            raise LaunchError("t3")
        if sys.argv[1:] == ["--app-error"]:
            raise LaunchError("app")
        if sys.argv[1:] == ["--port-error"]:
            raise LaunchError("port")
        if not installed() or (SYSTEM.fullmatch(key) and not (ROOT / "system-v1").is_file()):
            raise LaunchError("install")
        url = sys.stdin.buffer.read(8193).decode("ascii") if sys.argv[1:] == ["--open"] else ""
        show(url, key)
        return 0
    except LaunchError as exc:
        reason = str(exc)
    except (OSError, ValueError, TypeError, RecursionError, KeyError):
        reason = "worker"
    if reason == "cancelled":
        return 0
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication(["kvm-browser"])
    message = {
        "disk": "Couldn’t open the workspace disk. Check for a transfer in progress and keep 4 GiB free for first boot.",
        "system": "Debian could not finish setup. Rebuild the guest image and retry. Your disk is preserved.",
        "active": "Stop the existing guest before opening another app. Save any work in it first.",
        "app": "The selected app stopped. Check for updates in App Store and retry.",
        "t3": "Couldn’t connect to the local T3 server. Keep it running and retry from T3 Code.",
        "worker": "The background worker disconnected. Check chroot permissions and retry.",
        "startup": "The guest didn’t finish starting. Check free memory and rebuild App compatibility if this repeats.",
        "package": "Couldn’t prepare the app. Check internal storage and reinstall the AI app in Cutefish.",
        "install": "Install or rebuild App compatibility in App Store → AI.",
        "busy": "A browser is starting or a sign-in is pending. Finish it before starting another.",
        "unavailable": "KVM API 12 was unavailable to the approved worker. No VM was started.",
        "start": "KVM wasn’t approved or is unavailable to this session. Check root access and /dev/kvm.",
        "timeout": "The background worker didn’t respond. Check chroot access and restart Cutefish.",
        **PHASES,
        "port": "The guest couldn’t reserve the return port. Start a fresh sign-in."
    }[reason]
    QMessageBox.warning(None, "App compatibility", message)
    return 1


if __name__ == "__main__":
    sys.exit(main())
