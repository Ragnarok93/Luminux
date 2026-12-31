# SPDX-License-Identifier: GPL-3.0-or-later
"""No accelerated Android VM assumed on Actions. Only this test substitutes TCG."""
import contextlib
import http.server
import os
from pathlib import Path
import runpy
import secrets
import select
import socket
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

kvm = runpy.run_path("/tmp/kvm_session.py")
assert kvm["installed"]() and os.geteuid() != 0
kvm["RUN"].mkdir(mode=0o700, exist_ok=True)
key = sys.argv[1]
assert key in ("external", "codex", "chatgpt")
assert os.getuid() == os.getgid() == 11001 and Path.home() == Path("/home/luminux")
home = Path.home()
project = home / "shared-ci"
defaults = home / ".config/mimeapps.list"
if key != "chatgpt":
    home.chmod(0o700)
    project.mkdir(mode=0o700)
    defaults.parent.mkdir(mode=0o700, exist_ok=True)
    defaults.write_text("[Default Applications]\nx-scheme-handler/https=cutefish-ci.desktop\n")
else:
    # The previous Codex boot used this same internal Home.
    assert (project / "codex.txt").is_file() and (project / ".git/index").is_file()
original_defaults = defaults.read_bytes()
host_file = project / "host.txt"
challenge = secrets.token_hex(16)
host_file.write_text(challenge)
host_file.chmod(0o600)
sender, receiver = socket.socketpair()
with sender, receiver:
    receiver.settimeout(3)
    kvm["send_home"](sender)
    home_fd = kvm["receive_home"](receiver)
assert os.path.samestat(os.fstat(home_fd), home.stat())
with host_file.open("rb") as regular:
    for invalid in ([regular.fileno()], [home_fd, home_fd], [home_fd] * 4):
        sender, receiver = socket.socketpair()
        with sender, receiver:
            before = len(os.listdir("/proc/self/fd"))
            socket.send_fds(sender, [b"H"], invalid)
            try:
                kvm["receive_home"](receiver)
            except PermissionError:
                pass
            else:
                raise AssertionError("Accepted malformed Home handoff")
            assert len(os.listdir("/proc/self/fd")) == before
sys.path.insert(0, "/tmp")
import kvm_payload
disk = kvm["RUN"] / "app.sqfs"
disk.unlink(missing_ok=True)
fd = None
if key != "external":
    kvm_payload.build(key, disk)
    fd = os.open(disk, os.O_RDONLY)
args = kvm["qemu_command"](fd, home_fd=home_fd)
assert "kvm" in args and "host" in args and not any("hostfwd" in arg for arg in args)
assert not any(x in args for x in ("-virtfs", "-vnc", "-qmp"))
assert args.count("-fsdev") == 1
assert args[args.index("-fsdev") + 1] == (
    f"local,id=home,path=/proc/self/fd/{home_fd},security_model=none,multidevs=forbid,writeout=immediate")
assert "virtio-9p-device,fsdev=home,mount_tag=luminux-home" in args
if key == "codex":
    args[args.index("-append") + 1] += " luminux.integrated=1"
args[args.index("kvm")] = "tcg"
args[args.index("host")] = "max"
args = [arg.replace("gic-version=host", "gic-version=3") for arg in args]
returns = []


class Client(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        returns.append(self.path)
        self.send_response(200)
        self.end_headers()


def round_trip(control, lines):
    # A real connection to each loopback device with no external login.
    with http.server.HTTPServer(("127.0.0.1", 48423), Client) as listener:
        listener.timeout = 45
        server = threading.Thread(target=listener.handle_request, daemon=True)
        server.start()
        bridge = kvm["Bridge"](runpy.run_path("/tmp/luminux-browser"))
        auth = "https://auth.openai.com/oauth/authorize?" + urlencode(dict(
            client_id="test", response_type="code", code_challenge="a"*43, code_challenge_method="S256",
            redirect_uri="http://127.0.0.1:48423/auth/callback", state="ci-test"))
        request = bridge.request(auth)
        request["url"] = "https://example.invalid/"
        kvm["send"](control, request)
        control.settimeout(45)
        events = set()
        while events != {"opened", "return"}:
            for message in lines.read(control):
                assert message["id"] == request["id"]
                assert message["event"] in {"opened", "return"}
                events.add(message["event"])
                if message["event"] == "return":
                    assert bridge.result(message) and not bridge.result(message)
                    kvm["send"](control, {"op": "result", "id": request["id"], "ok": True})
        server.join(5)
        assert returns == ["/auth/callback?code=synthetic&state=ci-test"]
    print("Verified single-use guest-to-Cutefish callback over virtio")


def check_t3(control, lines):
    paired = threading.Event()

    class Pairing(Client):
        def do_GET(self):
            if self.path == "/confirmed":
                paired.set()
            data = (b'<!doctype html><script>if(location.hash==="#token=synthetictest")'
                    b' fetch("/confirmed")</script>' if self.path == "/pair" else b"")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with contextlib.ExitStack() as scope:
        server = scope.enter_context(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pairing))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        scope.callback(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/pair#token=synthetictest"
        host = kvm["component"]("kvm_t3")["Host"](scope, kvm["RUN"], kvm["connect"])
        host.request(url)
        req = {"op": "t3", "id": secrets.token_hex(16), "url": url}
        control.settimeout(135)
        kvm["send"](control, req)
        assert next(lines.read(control)) == {"event": "opened", "id": req["id"]}
        assert paired.wait(125), "T3 window failed to return the synthetic pairing challenge"
        print("Verified sandboxed T3 window, private virtio loopback and fragment handoff")


window = threading.Event()
shutdown_errors = []


def console(output):
    for line in output:
        sys.stdout.buffer.write(line)
        if line.strip() == b"LUMINUX_GUEST_CHATGPT_WINDOW":
            window.set()
        if line.strip() in (b"LUMINUX_GUEST_SYNC_FAILED", b"LUMINUX_GUEST_UMOUNT_FAILED"):
            shutdown_errors.append(line.strip())


def verify_live_home(proc):
    # Only a live, bidirectional export can complete this exchange before
    # the guest agent starts. The guest reads the same path again after rename.
    response = project / f"{key}.txt"
    deadline = time.monotonic() + 90
    while not response.exists():
        assert proc.poll() is None, "Guest stopped during Home check"
        assert time.monotonic() < deadline, "Guest did not publish a file to Cutefish Home"
        time.sleep(.1)
    info = response.stat()
    assert info.st_uid == info.st_gid == 11001 and stat.S_IMODE(info.st_mode) == 0o600
    assert response.read_text() == challenge
    replacement = project / "host.tmp"
    replacement.write_text("updated:" + challenge)
    replacement.chmod(0o600)
    replacement.replace(host_file)


extra = (home_fd,) if fd is None else (fd, home_fd)
with subprocess.Popen(args, pass_fds=extra, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as proc:
    try:
        reader = threading.Thread(target=console, args=(proc.stdout,), daemon=True)
        reader.start()
        for i in range(200):
            if (kvm["RUN"] / "rfb").is_socket():
                break
            assert proc.poll() is None
            time.sleep(.1)
        with kvm["connect"]("control") as control, kvm["connect"]("rfb") as screen:
            screen.settimeout(240)
            assert screen.recv(12, socket.MSG_WAITALL).startswith(b"RFB 003.")
            verify_live_home(proc)
            control.settimeout(150)
            lines = kvm["Lines"]()
            event = next(lines.read(control))
            if key == "codex":
                assert event == {"event":"ready", "wayland": False}, event
                check_t3(control, lines)
            else:
                assert event == {"event":"ready"}, event
            print("Verified guest display and Chromium renderer PID isolation + seccomp")
            # The simulated login should test a live listener independent of
            # how long a separate Electron cold start takes on a TCG runner.
            round_trip(control, lines)
            operations = {"codex": ["terminal", "tab", "app"], "chatgpt": ["app"], "external": []}
            for op in operations[key]:
                req = {"id":secrets.token_hex(16), "op":op, "key":key}
                kvm["send"](control, req)
                assert next(lines.read(control)) == {"event":"opened","id":req["id"]}
            if key == "chatgpt":
                deadline = time.monotonic() + 300
                while not window.is_set():
                    assert proc.poll() is None, "Guest stopped during ChatGPT launch"
                    assert time.monotonic() < deadline, "No persistent ChatGPT window under TCG"
                    if select.select([control], [], [], 1)[0]:
                        for message in lines.read(control):
                            raise AssertionError(message.get("event"))
            # The controller must keep the export pinned until QEMU has
            # exited. Only the real KVM worker is replaced on the runner.
            lease, guard = socket.socketpair()
            with lease, guard:
                def reap():
                    proc.wait(timeout=25)
                    guard.close()
                watcher = threading.Thread(target=reap, daemon=True)
                watcher.start()
                kvm["shutdown"](control, lease)
                assert proc.returncode == 0
                watcher.join(timeout=2)
                assert not watcher.is_alive()
            reader.join(timeout=5)
            assert not reader.is_alive() and not shutdown_errors, shutdown_errors
            assert defaults.read_bytes() == original_defaults
            assert (project / ".git/index").is_file()
            print(f"Verified shared Home, live replacements, Git and unchanged desktop defaults for {key}")
    finally:
        kvm["finish"](proc)
        if fd is not None:
            os.close(fd)
        os.close(home_fd)
