# SPDX-License-Identifier: GPL-3.0-or-later
"""Carry T3 HTTP and WebSocket streams over one dedicated virtio port.

The desktop chooses one local T3 server from its own launcher. There is no
destination field in frames from the guest. No host TCP port is opened.
"""
import contextlib
import os
from pathlib import Path
import re
import runpy
import socket
import stat
import threading

PAIR = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})/pair#token=[A-Za-z0-9._~-]{8,1024}")


def target(url):
    match = PAIR.fullmatch(url)
    if not match or not 1024 <= int(match[1]) <= 65535:
        raise ValueError("Invalid T3 pairing request")
    return ("127.0.0.1", int(match[1]))


def transport(wire, endpoint, listener=None):
    api = runpy.run_path(str(Path(__file__).with_name("kvm_graphics.py")))
    try:
        api["relay"](wire, endpoint, listener)
    except (OSError, ValueError):
        pass


class Host:
    def __init__(self, scope, directory, connect):
        self.scope = scope
        self.connect = connect
        self.endpoint = None
        self.marker = directory / "t3-active"
        self.marker.unlink(missing_ok=True)

    def request(self, url):
        endpoint = target(url)
        if self.endpoint:
            if endpoint != self.endpoint or not self.thread.is_alive():
                raise BlockingIOError("T3 is already connected")
            return
        # Check the local server before exposing a relay, never probe an
        # address read from a VM or the browser's navigation history.
        with socket.create_connection(endpoint, timeout=2):
            pass
        wire = self.scope.enter_context(self.connect("t3"))
        def forward():
            try:
                transport(wire.fileno(), endpoint)
            finally:
                self.marker.unlink(missing_ok=True)
        self.marker.touch(mode=0o600, exist_ok=False)
        self.thread = threading.Thread(target=forward, daemon=True)
        self.thread.start()
        self.endpoint = endpoint
        def stop():
            with contextlib.suppress(OSError):
                wire.shutdown(socket.SHUT_RDWR)
            self.thread.join(timeout=2)
            self.marker.unlink(missing_ok=True)
        self.scope.callback(stop)


def guest(url):
    # Linux guest loopback is separate from the phone. Preserve the exact
    # authority used for pairing, WebSockets and the browser's Origin header.
    endpoint = target(url)
    port, = [Path("/dev") / p.name for p in Path("/sys/class/virtio-ports").glob("vport*")
             if (p / "name").read_text().strip() == "org.luminux.t3"]
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(endpoint)
    listener.listen(12)
    wire = os.open(port, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISCHR(os.fstat(wire).st_mode):
        os.close(wire)
        listener.close()
        raise ValueError("Invalid T3 transport")

    def forward():
        with listener:
            try:
                transport(wire, None, listener)
            finally:
                os.close(wire)
    threading.Thread(target=forward, daemon=True).start()
    return endpoint
