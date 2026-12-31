# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the actual T3 multiplexing path without real pairing material."""
import contextlib
import os
from pathlib import Path
import runpy
import socket
import tempfile
import threading

assets = Path(__file__).resolve().parent
if not (assets / 'kvm_t3.py').is_file():
    assets = assets.parent / "app/src/main/assets"
session = runpy.run_path(str(assets / "kvm_session.py"))
t3 = runpy.run_path(str(assets / "kvm_t3.py"))
phase = session["boot_phase"]
assert phase("accelerator", b"LUMINUX_GUEST_KERNEL\nLUMINUX_GUEST_ROOT") == "home"
assert phase("kernel", b"private text") == "kernel"
assert phase("network", b"Cannot allocate memory") == "memory"
assert phase("kernel", b"untrusted No space left on device") == "space"
assert set(session["PHASES"]) >= {"accelerator", "display", "home", "memory", "sandbox"}
for reason in ("memory", "untrusted-secret"):
    a, b = socket.socketpair()
    with a, b:
        a.sendall(("!" + reason + "\n").encode())
        try:
            session["stopped"](b)
            raise AssertionError()
        except session["LaunchError"] as exc:
            assert str(exc) == ("memory" if reason == "memory" else "worker")

url = "http://127.0.0.1:3773/pair#token=abcdefgh"
for broken in ("https://example.org", "https://127.0.0.1:3773/pair#token=abcdefgh", url + "\n",
               url + "?url=http://example.org", url.replace("3773", "65536"),
               url.replace("3773", "1000"), url.replace("127.0.0.1", "0.0.0.0"),
               url.replace("127.0.0.1", "127.0.0.1@example.org"), url.replace("pair", "other"),
               url.replace("abcdefgh", "a"*1025), url.replace("abcdefgh", "a")):
    try:
        t3["target"](broken)
        raise AssertionError("Accepted an invalid T3 URL")
    except ValueError:
        pass

with contextlib.ExitStack() as stack:
    def listen():
        listener = stack.enter_context(socket.socket())
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        listener.settimeout(4)
        return listener

    server, guest = listen(), listen()
    guest.settimeout(None)
    url = url.replace("3773", str(server.getsockname()[1]))
    a, b = (stack.enter_context(s) for s in socket.socketpair())
    directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    with contextlib.ExitStack() as session_scope:
        bridge = t3["Host"](session_scope, directory, {"t3": a}.__getitem__)
        bridge.request(url)
        server.accept()[0].close()
        assert bridge.marker.is_file()
        bridge.request(url)
        try:
            bridge.request(url.replace(str(server.getsockname()[1]), str(guest.getsockname()[1])))
            raise AssertionError("Reassigned a running relay")
        except BlockingIOError:
            pass
        thread = threading.Thread(target=t3["transport"], args=(b.fileno(), None, guest), daemon=True)
        thread.start()
        for index in range(2):
            client = stack.enter_context(socket.create_connection(guest.getsockname(), timeout=3))
            origin = stack.enter_context(server.accept()[0])
            origin.settimeout(3)
            data = b"GET / HTTP/1.1\r\nUpgrade: websocket\r\n\r\n"
            client.sendall(data)
            assert origin.recv(len(data), socket.MSG_WAITALL) == data
            data = os.urandom(80000)
            origin.sendall(data)
            received = bytearray()
            while len(received) < len(data):
                chunk = client.recv(8192)
                assert chunk
                received.extend(chunk)
            assert data == received
    assert not bridge.marker.exists()
    thread.join(3)
    assert not thread.is_alive()
print("Verified private app transport, concurrent T3 streams, fixed destination, teardown and failure labels")
