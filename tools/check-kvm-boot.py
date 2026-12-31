# SPDX-License-Identifier: GPL-3.0-or-later
"""No accelerated Android VM assumed on Actions. Only this test substitutes TCG."""
import http.server
import os
from pathlib import Path
import runpy
import secrets
import select
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode

kvm = runpy.run_path("/tmp/kvm_session.py")
assert kvm["installed"]() and os.geteuid() != 0
kvm["RUN"].mkdir(mode=0o700, exist_ok=True)
key = sys.argv[1]
assert key in ("codex", "chatgpt")
sys.path.insert(0, "/tmp")
import kvm_payload
disk = kvm["RUN"] / "app.sqfs"
disk.unlink(missing_ok=True)
kvm_payload.build(key, disk)
fd = os.open(disk, os.O_RDONLY)
args = kvm["qemu_command"](fd)
assert "kvm" in args and "host" in args and not any("hostfwd" in arg for arg in args)
assert not any(x in args for x in ("-virtfs", "-fsdev", "-vnc", "-qmp"))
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


window = threading.Event()


def console(output):
    for line in output:
        sys.stdout.buffer.write(line)
        if line.strip() == b"LUMINUX_GUEST_CHATGPT_WINDOW":
            window.set()


with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as proc:
    try:
        threading.Thread(target=console, args=(proc.stdout,), daemon=True).start()
        for i in range(200):
            if (kvm["RUN"] / "rfb").is_socket():
                break
            assert proc.poll() is None
            time.sleep(.1)
        with kvm["connect"]("control") as control, kvm["connect"]("rfb") as screen:
            screen.settimeout(240)
            assert screen.recv(12, socket.MSG_WAITALL).startswith(b"RFB 003.")
            control.settimeout(150)
            lines = kvm["Lines"]()
            event = next(lines.read(control))
            assert event == {"event":"ready"}, event
            print("Verified guest display and Chromium renderer PID isolation + seccomp")
            # The simulated login should test a live listener independent of
            # how long a separate Electron cold start takes on a TCG runner.
            round_trip(control, lines)
            for op in (["terminal", "tab", "app"] if key == "codex" else ["app"]):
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
            kvm["send"](control, {"op":"stop"})
            assert proc.wait(timeout=25) == 0
    finally:
        kvm["finish"](proc)
        os.close(fd)
