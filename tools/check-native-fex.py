# SPDX-License-Identifier: GPL-3.0-or-later
"""Direct Linux FEX tests. No network access, root or installed FEX required."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
spec = importlib.util.spec_from_file_location("native_fex", ASSETS / "native_fex.py")
native = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
spec.loader.exec_module(native)


class DirectFex(unittest.TestCase):
    def test_chroot_only(self):
        for uid, page, env in ((0, 4096, {"LUMINUX_KVM": "1"}),
                               (11001, 4096, {}),
                               (11001, 4096, {"LUMINUX_KVM": "1", "PROOT_LOADER": "loader"}),
                               (11001, 4096, {"LUMINUX_KVM": "1", "LUMINUX_SYSTEM_GUEST": "1"}),
                               (11001, 16384, {"LUMINUX_KVM": "1"})):
            with self.subTest(uid=uid, env=env, page=page), patch.dict(os.environ, env, clear=True), \
                    patch.object(os, "getuid", return_value=uid), patch.object(os, "geteuid", return_value=uid), \
                    patch.object(os, "uname", return_value=SimpleNamespace(machine="aarch64")), \
                    patch.object(os, "sysconf", return_value=page), self.assertRaises(ValueError):
                native.require_chroot()

    def test_private_apt(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env, (update, fetch) = native.apt_plan(folder)
            self.assertEqual(update[-1], "update")
            self.assertIn("--download-only", fetch)
            self.assertIn("libstdc++6:amd64", fetch)
            self.assertIn("hello:amd64", fetch)
            for cmd in (update, fetch):
                self.assertIn(f"Dir::State::status={folder}/status", cmd)
                self.assertIn(f"Dir::Cache={folder}", cmd)
                self.assertIn("APT::Get::AllowUnauthenticated=false", cmd)
            sources = (folder / "debian.list").read_text().splitlines()
            self.assertTrue(sources)
            self.assertTrue(all("signed-by=/usr/share/keyrings/debian-archive-keyring.gpg" in line
                                and "https://deb.debian.org/" in line for line in sources))
            self.assertIn(f'Dir::Etc::Parts "{folder}/empty"', Path(env["APT_CONFIG"]).read_text())

    def test_unexpected_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "hello_1_arm64.deb").touch()
            with self.assertRaises(ValueError):
                native.extract(folder, folder / "root")

    def test_no_publication_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(native, "BASE", Path(tmp)), \
                patch.object(native, "CURRENT", Path(tmp) / "current"), \
                patch.dict(native.FEX, fetch=unittest.mock.Mock(side_effect=ValueError("bad digest"))), \
                patch.object(native.sp, "run") as run:
            with self.assertRaises(ValueError):
                native.setup()
            run.assert_not_called()
            self.assertFalse(native.CURRENT.exists())

    def test_probe_must_check_result(self):
        with patch.dict(native.FEX, verified=lambda folder: True):
            for status, msg in ((1, b"Hello, world!"), (0, b"")):
                with patch.object(native.sp, "run", return_value=subprocess.CompletedProcess([], status, msg)), \
                        self.assertRaises(ValueError):
                    native.probe(Path("/release"))

    def test_elf_and_literal_arguments(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(native.FEX, verified=lambda folder: True), \
                patch.dict(os.environ, FEX_ROOTFS="/wrong", LD_PRELOAD="wrong.so"), \
                patch.object(os, "execve") as launch:
            path = Path(tmp) / "file with spaces"
            path.write_bytes(b"#!/bin/sh")
            path.chmod(0o755)
            with self.assertRaises(ValueError):
                native.run([str(path)])
            launch.assert_not_called()
            path.write_bytes(native.FEX["MAGIC"])
            args = [str(path), "$HOME", ";", "--verbose"]
            native.run(args)
            binary, argv, env = launch.call_args.args
            self.assertEqual(binary, native.CURRENT / "bin/FEX")
            self.assertEqual(argv, [str(binary), *args])
            self.assertEqual(env["FEX_ROOTFS"], str(native.CURRENT / "root"))
            self.assertNotIn("LD_PRELOAD", env)


if __name__ == "__main__":
    unittest.main()
