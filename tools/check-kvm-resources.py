# SPDX-License-Identifier: GPL-3.0-or-later
"""Adaptive VM policy, isolated control transport and real QEMU device setup."""
import errno
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import time
from unittest.mock import call, patch

assets = Path(__file__).resolve().parent
if not (assets / "kvm_resources.py").is_file():
    assets = assets.parent / "app/src/main/assets"
api = runpy.run_path(str(assets / "kvm_resources.py"))
budget = api["budget"]
module = budget.__globals__
Governor = api["Governor"]
MIB = api["MIB"]

with patch.object(Path, "read_text", return_value="MemTotal: 8388608 kB\nMemAvailable: 3145728 kB\nSwapFree: 8388608 kB\n"):
    assert api["memory"]() == (8192, 3072)
with patch.object(Path, "read_text", return_value="some avg10=53.21 avg60=20.13\nfull avg10=0.25 avg60=0.19\n"):
    assert api["pressure"]("cpu", "some") == 53.21
    assert api["pressure"]("memory", "full") == .25
with patch.object(Path, "read_text", side_effect=PermissionError):
    assert api["memory"]() is None and api["pressure"]("cpu", "some") is None


def low_space_or_ram(action, error):
    try:
        action()
    except OSError as exc:
        assert exc.errno == error
    else:
        raise AssertionError("Unsafe startup budget accepted")


caps = {9: 16, 66: 256, 165: 40}
with patch.object(os, "sched_getaffinity", return_value=set(range(10))), \
        patch.dict(module, capability=lambda _, key: caps[key], memory=lambda: (8192, 6400)):
    assert budget(99) == (10, 5120)
    caps[165] = 0
    caps[9] = 4
    assert budget(99) == (4, 3072)
    caps[66] = 3
    with patch.dict(module, memory=lambda: None):
        assert budget(99) == (3, 1536)
    with patch.dict(module, memory=lambda: (8192, 1900)):
        assert budget(99) == (3, 1024)
    with patch.dict(module, memory=lambda: (8192, 800)):
        low_space_or_ram(lambda: budget(99), errno.ENOMEM)
    with patch.dict(module, space=lambda _: 100):
        low_space_or_ram(lambda: Governor([], [], 99, 7), errno.ENOSPC)

target = api["target"]
assert target(4096, 3072, 1200, (8192, 900), False) == 2816
assert target(4096, 3072, 1200, (8192, 2700), True) == 2816
assert target(4096, 3072, 500, (8192, 900), False) == 3072
assert target(4096, 1024, 700, (8192, 500), False) == 1024
assert target(4096, 3072, 400, (8192, 3200), False) == 3328
assert target(4096, 3968, 400, (8192, 3200), False) == 4096
assert target(4096, 3072, 400, (8192, 1500), False) == 3072
assert api["write_limit"](920, 0) == 16 * MIB
assert api["write_limit"](1152, 16 * MIB) == 16 * MIB

board = ["qemu-system-aarch64", "-no-user-config", "-nodefaults", "-machine",
         "virt,highmem=off,gic-version=3", "-cpu", "max", "-accel", "tcg", "-m", "1536M",
         "-smp", "2", "-display", "none", "-monitor", "none", "-S", "-sandbox",
         "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]
with patch.dict(module, budget=lambda _: (10, 4096)), Governor(board.copy(), [], -1) as governor:
    # Change only vCPU threads belonging to this worker's QEMU process.
    eligible = set(range(10))
    governor.threads = {10: eligible, 42: eligible}
    with patch.object(governor, "_owns", side_effect=lambda tid: tid == 10), \
            patch.object(os, "sched_getaffinity", return_value=eligible) as current, \
            patch.object(os, "sched_setaffinity") as adjust:
        with patch.dict(module, pressure=lambda *_: 40):
            governor._cpu()
            adjust.assert_called_once_with(10, set(range(2, 10)))
        current.side_effect = lambda tid: eligible if not tid else set(range(2, 10))
        with patch.dict(module, pressure=lambda *_: 5):
            governor._cpu()
            assert adjust.call_args == call(10, eligible) and adjust.call_count == 2

    # Ignore absent, invalid or already-consumed guest observations.
    invalid = {"last-update": 1, "stats": {"stat-available-memory": 2**64 - 1}}
    fresh = {"last-update": 2, "stats": {"stat-available-memory": 1200 * MIB}}
    reports = [None, invalid, fresh, {"actual": 3072 * MIB}, {}, fresh]
    with patch.dict(module, memory=lambda: (8192, 600)), \
            patch.object(governor, "_command", side_effect=reports) as command:
        for _ in range(4):
            governor._ram()
        assert [c for c in command.call_args_list if c.args == ("balloon",)] == [
            call("balloon", value=2816 * MIB)]
    governor.child.sendall(b"not-json\n")
    governor.started(567)
    governor.tick()
    assert governor.disabled

if shutil.which(board[0]):
    with tempfile.NamedTemporaryFile() as state:
        state.truncate(32 * MIB)
        cmd = board + ["-drive", f"file={state.name},if=none,id=state,format=raw,discard=unmap,detect-zeroes=unmap",
                       "-device", "virtio-blk-device,drive=state"]
        extra = []
        with patch.dict(module, budget=lambda _: (10, 4096), pressure=lambda *_: 0, space=lambda _: 4096), \
                Governor(cmd, extra, -1, state.fileno()) as governor:
            assert len(extra) == 1 and f"socket,id=budget,fd={extra[0]},server=off" in cmd
            assert not any("server=on" in x or "tcp:" in x for x in cmd)
            assert "highmem=on" in cmd[cmd.index("-machine")+1]
            with subprocess.Popen(cmd, pass_fds=extra, stdin=subprocess.DEVNULL) as proc:
                try:
                    governor.started(proc.pid)
                    # The paused test machine has no guest init milestone.
                    governor.channel.settimeout(5)
                    end = time.monotonic() + 10
                    while not governor.ready and not governor.disabled:
                        assert time.monotonic() < end and proc.poll() is None
                        governor.tick()
                        time.sleep(.05)
                    assert governor.ready and not governor.disabled and not governor.last
                    assert len(governor._command("query-cpus-fast")) == 10
                    assert governor._command("query-balloon") == {"actual": 4096 * MIB}
                    for free, bps in ((400, 4 * MIB), (2300, 0)):
                        with patch.dict(module, space=lambda _: free):
                            governor._disk()
                        disk, = governor._command("query-block")
                        assert disk["inserted"]["bps_wr"] == bps
                    governor._command("quit")
                    assert proc.wait(timeout=5) == 0
                finally:
                    if proc.poll() is None:
                        proc.kill()
        print("Verified paused ARM64 TCG high-memory board, balloon, private QMP and reversible disk pacing")
print("Checked KVM resource discovery, pressure, recovery, stale statistics and startup safeguards")
