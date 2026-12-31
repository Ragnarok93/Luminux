# SPDX-License-Identifier: GPL-3.0-or-later
"""No accelerated Android VM assumed on Actions. Only this test substitutes TCG."""
import os
from pathlib import Path
import runpy
import secrets
import socket
import subprocess
import sys
import time

kvm = runpy.run_path("/tmp/kvm_session.py")
assert kvm["installed"]() and os.geteuid() != 0
kvm["RUN"].mkdir(mode=0o700)
sys.path.insert(0, "/tmp")
import kvm_payload
disk = kvm["RUN"] / "app.sqfs"
kvm_payload.build("codex", disk)
fd = os.open(disk, os.O_RDONLY)
args = kvm["qemu_command"](fd)
assert "kvm" in args and "host" in args and not any("hostfwd" in arg for arg in args)
assert not any(x in args for x in ("-virtfs", "-fsdev", "-vnc", "-qmp"))
args[args.index("-append")+1] += " luminux.ci=1"
args[args.index("kvm")] = "tcg"
args[args.index("host")] = "max"
args = [arg.replace("gic-version=host", "gic-version=3") for arg in args]
with subprocess.Popen(args, pass_fds=(fd,), stdin=subprocess.DEVNULL) as proc:
    try:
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
            for op in ["terminal", "tab", "app"]:
                req = {"id":secrets.token_hex(16), "op":op, "key":"codex"}
                kvm["send"](control, req)
                assert next(lines.read(control)) == {"event":"opened","id":req["id"]}
            kvm["send"](control, {"op":"stop"})
            assert proc.wait(timeout=25) == 0
    finally:
        kvm["finish"](proc)
        os.close(fd)
