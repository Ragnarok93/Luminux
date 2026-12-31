# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise real I/O, descriptor passing, routing and malformed disk rejection."""
import contextlib
import os
from pathlib import Path
import runpy
import socket
import tempfile
from unittest.mock import patch

base = Path(__file__).absolute().parent
if not (base / 'kvm_workspace.py').is_file():
    base = base.parent / 'app/src/main/assets'
session = runpy.run_path(str(base / 'kvm_session.py'))
workspace = runpy.run_path(str(base / 'kvm_workspace.py'))
bench = runpy.run_path(str(base / 'kvm_bench.py'))
assert session['SYSTEM'].fullmatch("system-1-1-0")
assert session['SYSTEM'].fullmatch("system-2-0-1/codex")[4] == "codex"
assert not session['SYSTEM'].fullmatch("system-2-0-1/../xterm")
assert not any(session['SYSTEM'].fullmatch(key) for key in ("system-4-0-0", "system-2-0-3", "system-0-0-0\n"))
cmd = ["-accel", "kvm"]
session['configure_device'](cmd, 9)
assert cmd == ["-accel", "kvm,device=/dev/fdset/1", "-add-fd", "fd=9,set=1,opaque=luminux-kvm"]


def reject(call, exception=(OSError, ValueError)):
    try:
        call()
    except exception:
        return
    raise AssertionError("Accepted an invalid workspace operation")


with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
    root = Path(tmp)
    transfer = workspace['transfer']
    image = root / 'state'
    test_size = 4 * 1024**2
    with image.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.truncate(test_size)
        f.seek(1080)
        f.write(b'\x53\xef')
        f.seek(test_size-500)
        f.write(os.urandom(500))
    original = image.read_bytes()
    stack.enter_context(patch.dict(transfer.__globals__, BASE=root, DISK=image, SIZE=test_size))
    archive = root / "backup.gz"
    progress = []
    with workspace['disk']() as fd:
        assert os.path.samestat(os.fstat(fd), image.stat())
        reject(lambda: transfer(False, archive, progress.append), BlockingIOError)
        with contextlib.ExitStack() as pair:
            a, b = (pair.enter_context(x) for x in socket.socketpair())
            if os.geteuid() >= 10000 and Path("/home/luminux").is_dir():
                session["send_home"](a)
                socket.send_fds(a, [b"D\x01\x00"], [fd])
                home = session["receive_home"](b)
                state, profile, windows = session["disk_handoff"](b)
                assert profile == 1 and not windows
                assert os.path.samestat(os.fstat(fd), os.fstat(state))
                os.close(state)
                os.close(home)
            for data in (b'X',b'D\x03\x01',b'D\x01\x02'):
                socket.send_fds(a,[data],[fd])
                reject(lambda:session['disk_handoff'](b))
            socket.send_fds(a,[b'D\x01\x01'],[fd])
            handed, profile, windows = session['disk_handoff'](b)
            assert profile == 1 and windows and os.path.samestat(os.fstat(fd),os.fstat(handed))
            os.close(handed)
    def cancel(_):
        raise InterruptedError()
    reject(lambda: transfer(False, archive, cancel), InterruptedError)
    assert not archive.exists() and image.read_bytes() == original
    transfer(False, archive, progress.append)
    assert progress[-1] == 2*test_size
    reject(lambda: transfer(False, archive, progress.append), FileExistsError)
    now = b'Z' + original[1:]
    image.write_bytes(now)
    bad = root / "truncated.gz"
    bad.write_bytes(archive.read_bytes()[:-9])
    reject(lambda: transfer(True, bad, progress.append), (EOFError, OSError))
    assert image.read_bytes() == now
    transfer(True, archive, progress.append)
    assert image.read_bytes() == original and next(root.glob("previous-*")).read_bytes() == now
    alias = root / "alias"
    alias.symlink_to(archive)
    reject(lambda: transfer(True, alias, progress.append))
    assert image.read_bytes() == original
    image.chmod(0o644)
    reject(lambda: stack.enter_context(workspace["disk"]()))
    image.chmod(0o600)
    image.write_bytes(b"corrupt")
    reject(lambda: stack.enter_context(workspace["disk"]()))
    assert image.read_bytes() == b"corrupt"

assert "+50%" in bench["report"]([100]*3,[150]*3,1.1)
reject(lambda: bench["report"]([100]*3, [100,True,100],1.1))
print("Verified private disk, exclusive access, interruption, restore, device delegation, workspace options and timings")
