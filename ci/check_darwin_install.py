#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Disposable upstream-shaped archives, no network or execution of their contents."""
from contextlib import redirect_stderr, redirect_stdout
import fcntl
import hashlib
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
import darwin_install as setup


def build(path, entries):
    parents = set()
    with tarfile.open(path, "w:xz", preset=0) as archive:
        for name, payload in entries:
            for directory in reversed(Path(name).parents):
                if directory not in parents:
                    member = tarfile.TarInfo("./" + str(directory) if directory.parts else ".")
                    member.type = tarfile.DIRTYPE
                    archive.addfile(member)
                    parents.add(directory)
            member = tarfile.TarInfo(name if name.startswith("/") else "./" + name)
            if isinstance(payload, bytes):
                member.mode = 0o6755
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
            else:
                member.type, member.linkname = payload
                archive.addfile(member)
    return path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()


class DarwinInstall(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name)
        self.dest = self.source / ".local/opt/luminux-darling"
        self.host = self.source / "host-arm64.tar.xz"
        self.guest = self.source / "macho.tar.xz"
        self.pin = {self.host.name: build(self.host, [("opt/darling/" + str(p), b"arm")
                                                    for p in setup.PROGRAMS])}
        self.image = "opt/darling/libexec/darling/"
        self.make_guest()
        self.output = io.StringIO()
        for scope in (patch.object(setup, "ARCHIVES", self.pin),
                      patch.object(setup, "DESTINATION", self.dest),
                      patch.object(setup, "FREE_REQUIRED", 0),
                      patch.object(os, "getuid", return_value=1000),
                      patch.object(os, "geteuid", return_value=1000),
                      redirect_stdout(self.output)):
            scope.__enter__()
            self.addCleanup(scope.__exit__, None, None, None)

    def make_guest(self, *extra):
        self.pin[self.guest.name] = build(self.guest, [
            ("opt/darling/" + str(setup.CORE), b"universal"), *extra])

    def assert_clean(self):
        self.assertFalse(os.path.lexists(self.dest))
        self.assertFalse(list(self.dest.parent.glob(".darling-*")))

    def test_unprivileged_atomic_install(self):
        self.make_guest((self.image + "dev", (tarfile.SYMTYPE, "/Volumes/SystemRoot/dev")),
                        (self.image + "alias", (tarfile.SYMTYPE, "usr/lib/system/libsystem_kernel.dylib")),
                        (self.image + "Volumes/DarlingEmulatedDrive", (tarfile.SYMTYPE, "/")))
        setup.install(self.source)
        image = self.dest / setup.IMAGE
        self.assertEqual((image / "alias").read_bytes(), b"universal")
        self.assertEqual((image / "dev").resolve(), image / "Volumes/SystemRoot/dev")
        self.assertEqual((image / "Volumes/DarlingEmulatedDrive").resolve(), image)
        for program in (*setup.PROGRAMS, setup.CORE):
            self.assertEqual((self.dest / program).stat().st_mode & 0o7777, 0o700)
        self.assertEqual((self.dest / setup.MARKER).read_text(), setup.BUILD + "\n")
        self.assertIn("Darling installed.", self.output.getvalue())
        self.assertNotIn(str(self.source), self.output.getvalue())
        with self.assertRaises(setup.InstallError):
            setup.install(self.source)
        self.assertEqual((image / "alias").read_bytes(), b"universal")

    def test_no_replacement_even_if_empty_directory_appears_during_install(self):
        def race(message):
            if "framework links" in message:
                self.dest.mkdir()
        with patch.object(setup, "progress", side_effect=race), self.assertRaises(FileExistsError):
            setup.install(self.source)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_refuse_root_and_low_space(self):
        with patch.object(os, "geteuid", return_value=0), self.assertRaises(setup.InstallError):
            setup.install(self.source)
        with patch.object(setup, "FREE_REQUIRED", 2**63), self.assertRaisesRegex(setup.InstallError, "5 GiB"):
            setup.install(self.source)
        self.assert_clean()

    def test_refuse_symlinked_install_parent(self):
        self.dest.parent.parent.symlink_to(self.source)
        with self.assertRaises(setup.InstallError):
            setup.install(self.source)
        self.assertFalse((self.source / "opt").exists())

    def test_hash_size_and_symlink_checks_precede_unpack(self):
        with patch.object(setup, "unpack", side_effect=AssertionError("unverified archive")):
            data = self.guest.read_bytes()
            for bad in (data[:-1], bytes(len(data))):
                self.guest.write_bytes(bad)
                with self.assertRaises(setup.InstallError):
                    setup.install(self.source)
                self.assert_clean()
            self.guest.unlink()
            self.guest.symlink_to(self.host)
            with self.assertRaises(OSError):
                setup.install(self.source)
            self.assert_clean()

    def test_refuse_unsafe_entries(self):
        base = "opt/darling/"
        for members in [
            [(base + "../escape", b"file")], [("/unsafe", b"file")],
            [(base + "fifo", (tarfile.FIFOTYPE, ""))],
            [(base + "hard", (tarfile.LNKTYPE, "./opt/darling/bin/darling"))],
            [(base + "bin/darling", b"overwrite")],
            [(base + "escape", (tarfile.SYMTYPE, "../../outside"))],
            [(self.image + "escape", (tarfile.SYMTYPE, "/etc/shadow"))],
            [(self.image + "escape", (tarfile.SYMTYPE, "../outside-image"))],
            [(self.image + "a", (tarfile.SYMTYPE, "b")), (self.image + "b", (tarfile.SYMTYPE, "a"))],
            [(self.image + "a", (tarfile.SYMTYPE, "usr")), (self.image + "a/file", b"payload")],
        ]:
            with self.subTest(members=members):
                self.make_guest(*members)
                with self.assertRaises((setup.InstallError, setup.BundleError, tarfile.TarError, OSError)):
                    setup.install(self.source)
                self.assert_clean()

    def test_bounded_and_interrupted_extraction(self):
        for field in ("MAX_BYTES", "MAX_ITEMS"):
            with patch.object(setup, field, 1), self.assertRaises(setup.InstallError):
                setup.install(self.source)
            self.assert_clean()
        with patch.object(setup, "restore_links", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            setup.install(self.source)
        self.assert_clean()

    def test_recover_only_marked_scratch_after_lock_before_free_space_check(self):
        parent = self.dest.parent
        parent.mkdir(parents=True)
        scratch = parent / ".darling-interrupted"
        scratch.mkdir(mode=0o700)
        (scratch / setup.SCRATCH_MARKER).write_bytes(os.fsencode(scratch.name))
        (scratch / "runtime").mkdir()
        (scratch / "runtime/partial").write_bytes(b"incomplete")
        (scratch / "runtime/link").symlink_to(self.source)
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(setup.InstallError, "already running"):
                setup.install(self.source)
            self.assertTrue((scratch / "runtime/partial").exists())
        finally:
            os.close(fd)
        with patch.object(setup, "FREE_REQUIRED", 2**63), self.assertRaisesRegex(setup.InstallError, "5 GiB"):
            setup.install(self.source)
        self.assertFalse(scratch.exists())
        self.assertTrue(self.host.is_file())
        setup.install(self.source)
        self.assertTrue((self.dest / setup.MARKER).is_file())
        self.assertFalse((self.dest / setup.SCRATCH_MARKER).exists())

    def test_preserve_unknown_directories_and_symlinks(self):
        parent = self.dest.parent
        parent.mkdir(parents=True)
        unknown = parent / ".darling-unrelated"
        unknown.mkdir(mode=0o700)
        (unknown / "runtime").mkdir()
        (unknown / setup.SCRATCH_MARKER).write_bytes(b"different marker")
        linked = parent / ".darling-link"
        linked.symlink_to(unknown)
        bad = parent / ".darling-symlink-marker"
        bad.mkdir(mode=0o700)
        (bad / "runtime").mkdir()
        (bad / setup.SCRATCH_MARKER).symlink_to(self.host)
        setup.install(self.source)
        self.assertTrue((unknown / "runtime").is_dir())
        self.assertTrue(linked.is_symlink())
        self.assertTrue((bad / "runtime").is_dir())

    def test_cli_hides_private_paths(self):
        errors = io.StringIO()
        with patch.object(setup, "install", side_effect=OSError(str(self.source))), \
                patch.object(setup.signal, "signal"), redirect_stderr(errors):
            self.assertEqual(setup.main(), 1)
        self.assertTrue(errors.getvalue())
        self.assertNotIn(str(self.source), errors.getvalue())


if __name__ == "__main__":
    unittest.main()
