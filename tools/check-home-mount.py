#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real daemon, descriptor hand-off and native guest on a disposable Actions host."""
import array
import fcntl
import mmap
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import traceback
import uuid

uid = 11001
key = os.urandom(32)
copy_chunk = 256 * 1024
copy_data = os.urandom(8 * copy_chunk + 37)
refusals = {"wrong-key": b"V", "empty": b"V", "busy": b"B"}
creating = {"create", "fresh-create", "cancel-copy"}
offline = creating | {"verify", "fresh-verify", "first-reopen", "lost-client", "kvm-reopen"}


def offer(conn, document, credentials):
    rights = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [document.fileno()]))]
    assert conn.sendmsg([credentials], rights) == len(credentials)
    return conn.recvmsg(1, socket.CMSG_SPACE(4))


def client(control, name, backing, phase):
    # The app can open its selected document. Only a mounted directory may
    # return over SCM_RIGHTS. Never inspect the mounted Home with UID 0.
    os.setgroups([])
    os.setresgid(uid, uid, uid)
    os.setresuid(uid, uid, uid)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.settimeout(20)
        listener.bind("\0luminux-" + name)
        listener.listen(1)
        control.sendall(b"R")
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(40)
            pid, user, group = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            assert pid > 0 and user == 0
            credentials = bytes([phase in creating]) + (os.urandom(32) if phase == "wrong-key" else key)
            if phase == "retry":
                # Simulate a previous session still closing. Release the
                # lock and re-open through a fresh descriptor on the *same*
                # authenticated channel before the desktop starts.
                with backing.open("r+b") as held, backing.open("r+b") as first:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    data, ancillary, flags, _ = offer(conn, first, credentials)
                    assert data == b"B" and not flags and not ancillary
            with backing.open("x+b" if phase in creating else "r+b") as document:
                mounted(control, conn, document, phase, credentials)


def mounted(control, conn, document, phase, credentials):
    try:
        data, ancillary, flags, _ = offer(conn, document, credentials)
    except (ConnectionResetError, BrokenPipeError):
        assert phase == "blocked"
        return
    if phase in refusals:
        assert data == refusals[phase] and not flags and not ancillary, (phase, data, flags)
        return
    if phase == "blocked":
        assert not data and not ancillary
        return
    assert data == b"H" and not flags and len(ancillary) == 1, (phase, data, flags)
    level, kind, payload = ancillary[0]
    assert level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS
    directory, = struct.unpack("i", payload)
    try:
        assert os.fstat(directory).st_uid == uid
        if phase == "kvm":
            # Like the worker, this process is outside the original mount
            # namespace. Reopen the descriptor using QEMU's procfs path.
            reopened = os.open(f"/proc/self/fd/{directory}", os.O_RDONLY | os.O_DIRECTORY)
            try:
                assert os.path.samestat(os.fstat(reopened), os.fstat(directory))
                with os.fdopen(os.open("profile", os.O_RDONLY, dir_fd=reopened), "rb") as f:
                    assert f.read() == b"from-android\n"
            finally:
                os.close(reopened)
        if phase == "lost-client":
            # The Android watchdog shuts down the control connection if a
            # stalled transfer holds the private directory open. The broker
            # must release this mount without acknowledging a clean move.
            conn.settimeout(15)
            conn.shutdown(socket.SHUT_WR)
            assert conn.recv(1) == b""
            return
        if phase == "cancel-copy":
            # No per-file fsync in a fresh staging volume. At the next
            # checkpoint the cancelled client still performs the Q/D drain.
            for i in range(150):
                fd = os.open(str(i), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
                with os.fdopen(fd, "wb") as out:
                    out.write(b"unpublished")
        elif phase in ("fresh-create", "fresh-verify"):
            assert os.listdir(directory) == []
        elif phase == "first-reopen":
            with os.fdopen(os.open("first-save", os.O_RDONLY, dir_fd=directory), "rb") as f:
                assert f.read() == b"saved-on-first-launch\n"
        elif phase == "create":
            descriptor = os.open("profile", os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                                 0o600, dir_fd=directory)
            with os.fdopen(descriptor, "wb") as out:
                out.write(b"from-android\n")
                out.flush()
                os.fsync(out.fileno())
            # Match Android's copy buffer and finish with a short write.
            # The staged file relies on the mount's final sync and drain.
            descriptor = os.open("payload", os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                                 0o600, dir_fd=directory)
            with os.fdopen(descriptor, "wb", buffering=0) as out:
                for offset in range(0, len(copy_data), copy_chunk):
                    chunk = copy_data[offset:offset + copy_chunk]
                    written = out.write(chunk)
                    assert written == len(chunk)
            os.symlink("/", "pending-link", dir_fd=directory)
            os.rename("pending-link", "z:", src_dir_fd=directory, dst_dir_fd=directory)
        else:
            if phase in ("desktop", "shell", "retry", "first-desktop", "kvm"):
                # Android retains both descriptors through guest shutdown.
                # Keep the mount pinned for one last Android-side lookup.
                control.settimeout(340 if phase == "kvm" else 40)
                assert control.recv(1) == b""
            if phase == "first-desktop":
                assert os.listdir(directory) == ["first-save"]
            else:
                assert os.readlink("z:", dir_fd=directory) == "/"
            if phase in ("kvm", "kvm-reopen"):
                with os.fdopen(os.open("shared-ci/external.txt", os.O_RDONLY, dir_fd=directory), "rb") as f:
                    challenge = f.read()
                with os.fdopen(os.open("shared-ci/host.txt", os.O_RDONLY, dir_fd=directory), "rb") as f:
                    assert len(challenge) == 32 and f.read() == b"updated:" + challenge
                assert os.stat("shared-ci/.git/index", dir_fd=directory).st_size > 0
            if phase == "shell":
                # Executable mappings are a live guest requirement.
                with os.fdopen(os.open("profile", os.O_RDONLY, dir_fd=directory), "rb") as f:
                    with mmap.mmap(f.fileno(), 0, flags=mmap.MAP_PRIVATE,
                                   prot=mmap.PROT_READ | mmap.PROT_EXEC) as pages:
                        assert pages[:] == b"from-android\n"
            if phase == "verify":
                # Read the last checkpoint from the mounted directory, even though
                # the Android-side client cannot resolve the guest's mount path.
                with os.fdopen(os.open("apps.db", os.O_RDONLY, dir_fd=directory), "rb") as f:
                    header = f.read(20)
                    assert header[:16] == b"SQLite format 3\x00" and header[18:] == b"\x02\x02"
                for entry, expected in [("profile", "from-android"), ("shell-result", str(uid)),
                                        ("desktop-result", "from-desktop")]:
                    with os.fdopen(os.open(entry, os.O_RDONLY, dir_fd=directory)) as f:
                        assert f.read().strip() == expected
        if phase in ("create", "verify"):
            # Read back on the staging mount and after a full close and reopen.
            with os.fdopen(os.open("payload", os.O_RDONLY, dir_fd=directory), "rb") as f:
                for offset in range(0, len(copy_data), copy_chunk):
                    assert f.read(copy_chunk) == copy_data[offset:offset + copy_chunk]
                assert f.read(1) == b""
    finally:
        os.close(directory)
    if phase in offline:
        conn.sendall(b"Q")
    # Live sessions must acknowledge sync and close without Q, even
    # though the mount namespace and the guest have already exited.
    assert conn.recv(1) == b"D", phase


def run(binary, root, backing, phase, *arguments):
    name = "home-" + str(uuid.uuid4())
    runner, android = socket.socketpair()
    child = os.fork()
    if child == 0:
        runner.close()
        try:
            client(android, name, backing, phase)
        except BaseException:
            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    android.close()
    runner.settimeout(20)
    assert runner.recv(1) == b"R"
    command = "home" if phase in offline else "desktop" if arguments else "shell"
    if phase == "first-desktop":
        command = "desktop-browser"
    commands = """[ "$(/bin/busybox cat profile)" = from-android ] || exit 35
/bin/busybox id -u > shell-result
[ "$(/bin/sqlite3 -batch -bail apps.db 'PRAGMA journal_mode=WAL; BEGIN IMMEDIATE; CREATE TABLE apps(id INTEGER); INSERT INTO apps VALUES(42); COMMIT;')" = wal ] || exit 36
exit 0
"""
    try:
        guest = subprocess.run([binary, command, root, *arguments, name], text=True, input=commands,
                               stderr=subprocess.PIPE, timeout=330 if phase == "kvm" else 60)
    finally:
        runner.close()
    print(guest.stderr, end="", flush=True)
    assert os.waitpid(child, 0)[1] == 0, phase
    failed = phase in refusals or phase in ("blocked", "lost-client")
    assert guest.returncode == (125 if failed else 0), (phase, guest.returncode)
    if phase == "first-desktop":
        assert "Keeping standard chroot" in guest.stderr
        assert "shared Android process IDs, private mounts" in guest.stderr
        assert "Transport endpoint is not connected" not in guest.stderr
    if phase in refusals:
        assert "Home could not be opened" in guest.stderr
        assert "Transport endpoint is not connected" not in guest.stderr
    print("Live Home verified:", phase, flush=True)


def first_launch(work, binary, root, display, session):
    # Use the same PID-only EINVAL wrapper as the Android shared-PID smoke
    # test. Mount namespaces, FUSE and all credential checks remain real.
    tools = Path(__file__).resolve().parent
    shared = work / "helper-EINVAL"
    subprocess.run(["gcc", "-O2", "-Wall", "-Werror", "-DFORCE_PID_ERROR=EINVAL",
                    tools / "chroot.c", tools / "test-pid-namespace.c",
                    "-Wl,--wrap=unshare", "-o", shared], check=True)
    instance = str(uuid.uuid4())
    stage = root.parent.parent / (".stage-" + instance)
    shutil.copytree(root, stage / "rootfs", symlinks=True)
    subprocess.run(["chown", "-hR", f"{uid}:{uid}", stage], check=True)
    card = work / "lapdock"
    card.mkdir()
    os.chown(card, uid, uid)
    document = card / "document"
    partial = card / "partial"
    run(binary, stage / "rootfs", partial, "cancel-copy")
    with partial.open("r+b") as closed:
        fcntl.flock(closed, fcntl.LOCK_EX | fcntl.LOCK_NB)
    partial.unlink()
    run(binary, stage / "rootfs", document, "fresh-create")
    run(binary, stage / "rootfs", document, "lost-client")
    run(binary, stage / "rootfs", document, "fresh-verify")
    root = stage.rename(stage.with_name("linux-" + instance)) / "rootfs"

    # Cutefish package setup uses a temporary Home. At Exit 0 the real
    # document is closed, even if the user has not dismissed the console.
    with document.open("r+b") as idle:
        fcntl.flock(idle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    detached = card.rename(work / "offline")
    assert not document.exists()
    document = detached.rename(work / "reattached") / document.name
    desktop = display / "desktop.sh"
    original = desktop.read_bytes()
    try:
        desktop.write_text("""set -eu
[ "$LUMINUX_PIDS" = shared ]
[ "$LUMINUX_BROWSER_NS" = unavailable ]
cd /home/luminux
entries=$(/bin/busybox ls -A)
[ -z "$entries" ]
echo saved-on-first-launch > first-save
""")
        with (display / "lease").open("wb") as lease:
            fcntl.lockf(lease, fcntl.LOCK_EX, 1)
            run(shared, root, document, "first-desktop", session)
    finally:
        desktop.write_bytes(original)
    assert not list((root / "home/luminux").iterdir())
    run(binary, root, document, "first-reopen")
    print("Verified fresh empty Home reattached before first shared-PID desktop and saved file reopened", flush=True)


def check_kvm(helper, root, session):
    # The ARM64 job supplies its real Debian desktop and holds its lease.
    # Keep the native Home broker and its guest-local mount alive for one boot.
    assert not list((root / "home/luminux").iterdir())
    with tempfile.TemporaryDirectory() as path:
        work = Path(path)
        work.chmod(0o755)
        binary = work / "helper"
        shutil.copy2(helper, binary)
        shutil.copy2(helper.with_name("libluminux-homefs.so"), work)
        card = work / "card"
        card.mkdir()
        os.chown(card, uid, uid)
        backing = card / "home.lxhdb"
        run(binary, root, backing, "create")
        run(binary, root, backing, "kvm", session)
        assert not list((root / "home/luminux").iterdir())
        assert list(card.iterdir()) == [backing]
        moved = backing.rename(work / "moved.lxhdb")
        run(binary, root, moved, "kvm-reopen")
        print("Verified guest project after moving and reopening encrypted Home", flush=True)


def check(base, helper):
    assert Path("/dev/fuse").is_char_device()
    with tempfile.TemporaryDirectory() as path:
        work = Path(path)
        work.chmod(0o755)
        binary = work / "helper"
        shutil.copy2(helper, binary)
        shutil.copy2(helper.with_name("libluminux-homefs.so"), work)
        card = work / "card"
        card.mkdir()
        os.chown(card, uid, uid)
        backing = card / "document"
        instance = str(uuid.uuid4())
        systems = base / "no_backup/systems"
        stage = systems / (".stage-" + instance)
        root = stage / "rootfs"
        (root / "home/luminux").mkdir(parents=True)
        for folder in ("bin", "etc", "tmp", "dev", "proc"):
            (root / folder).mkdir()
        shutil.copy2(shutil.which("busybox"), root / "bin/busybox")
        (root / "bin/sh").symlink_to("busybox")
        # Run SQLite in the guest so canonicalizing its filename never leaves
        # the private mount namespace. Copy only the CI runner's CLI and libraries.
        cli = shutil.which("sqlite3")
        shutil.copy2(cli, root / "bin/sqlite3")
        for path in subprocess.check_output(["ldd", cli], text=True).split():
            if path.startswith("/"):
                dest = root / path.lstrip("/")
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
        (root / "etc/passwd").write_text("luminux:x:1000:1000::/home/luminux:/bin/sh\n")
        session = str(uuid.uuid4())
        display = base / "files" / ("display-" + session)
        display.mkdir(mode=0o700, parents=True)
        (display / "passwd").write_text(f"luminux:x:{uid}:{uid}::/home/luminux:/bin/sh\n")
        (display / "desktop.sh").write_text("""set -eu
cd /home/luminux
[ "$(/bin/busybox cat shell-result)" = 11001 ]
[ "$(/bin/sqlite3 -batch -bail apps.db 'PRAGMA journal_mode; SELECT id FROM apps; PRAGMA integrity_check;')" = "wal
42
ok" ]
echo from-desktop > desktop-result
""")
        subprocess.run(["chown", "-hR", f"{uid}:{uid}", base], check=True)
        first_launch(work, binary, root, display, session)
        run(binary, root, backing, "create")
        installed = systems / ("linux-" + instance)
        stage.rename(installed)
        root = installed / "rootfs"
        mountpoint = root / "home/luminux"
        run(binary, root, backing, "shell")
        assert not list(mountpoint.iterdir())
        with (display / "lease").open("wb") as lease:
            fcntl.lockf(lease, fcntl.LOCK_EX, 1)
            run(binary, root, backing, "desktop", session)
            # Disconnect the original, then present a different document at
            # the same path. No refusal may initialize it or start a guest.
            removed = work / "removed"
            backing.rename(removed)
            backing.touch()
            os.chown(backing, uid, uid)
            run(binary, root, backing, "empty", session)
            assert backing.stat().st_size == 0
            backing.unlink()
            removed.rename(backing)
            original = backing.read_bytes()
            run(binary, root, backing, "wrong-key", session)
            with backing.open("r+b") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                run(binary, root, backing, "busy")
            assert backing.read_bytes() == original
            assert not list(mountpoint.iterdir())
            # Recheck the SQLite WAL and row on a reattached drive. A busy
            # first open should recover without another desktop launch.
            run(binary, root, backing, "retry", session)
        assert not list(mountpoint.iterdir())
        run(binary, root, backing, "verify")
        assert list(card.iterdir()) == [backing]
        assert b"from-android" not in backing.read_bytes()
        (mountpoint / "pending").write_text("local")
        run(binary, root, backing, "blocked")
        assert (mountpoint / "pending").read_text() == "local"
        print("Verified migration, shell, desktop, SQLite WAL, executable mapping, symlink rename, "
              "and refusal to hide local data", flush=True)


if __name__ == "__main__":
    assert os.getuid() == 0
    if len(sys.argv) == 5 and sys.argv[2] == "kvm":
        check_kvm(Path(sys.argv[1]).resolve(), Path(sys.argv[3]), sys.argv[4])
        sys.exit(0)
    base = Path("/data/user/0/app.luminux.android")
    base.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        check(base, Path(sys.argv[1]).resolve())
    finally:
        shutil.rmtree(base)
