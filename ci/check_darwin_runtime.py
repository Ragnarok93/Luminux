#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise Luminux's nonroot protocol, including the upstream launcher in Actions."""
import json
import os
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
import darwin_runtime as runtime


class DarwinRuntime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.launcher = self.root / "bin/darling"
        self.prefix = self.root / "prefix"
        self.image = self.root / "libexec/darling"
        for key, path in (("DARLING", self.launcher), ("PREFIX", self.prefix)):
            change = patch.object(runtime, key, path)
            change.start()
            self.addCleanup(change.stop)
        self.facts = {
            "schema": 1, "darling": {"install_prefix": str(self.root), "setuid": False},
            "mode": {"selected": "nonroot", "privilege": "unprivileged"},
            "prefix": {"path": str(self.prefix), "state": "absent", "error": None,
                       "fs_mode": {"selected": "copy"}},
            "image": {"path": str(self.image), "exists": True, "slices": ["arm64"]},
            "container": {"running": False, "mode": None}
        }

    def fixture(self, body):
        self.launcher.parent.mkdir(exist_ok=True)
        self.launcher.write_text("#!/bin/sh\n" + body)
        self.launcher.chmod(0o700)

    @unittest.skipUnless(os.environ.get("UPSTREAM_LAUNCHER"), "needs the Actions-built launcher")
    def test_upstream_missing_image(self):
        with patch.object(runtime, "DARLING", Path(os.environ["UPSTREAM_LAUNCHER"])):
            with self.assertRaisesRegex(runtime.RuntimeUnavailable, "ARM64 Mach-O"):
                runtime.probe(runtime.environment())
        self.assertFalse(self.prefix.exists())

    def test_session_environment(self):
        with patch.dict(os.environ, {"DARLING_PROFILE": "test", "DARLING_ROOTLESS": "1", "DPREFIX": "/",
                                     "LD_LIBRARY_PATH": "/private", "LD_PRELOAD": "other",
                                     "WAYLAND_DISPLAY": "desk", "DISPLAY": ":2"}, clear=True):
            env = runtime.environment()
            self.assertEqual(env["DARLING_NONROOT"], "1")
            self.assertEqual(env["DPREFIX"], str(self.prefix))
            self.assertEqual((env["WAYLAND_DISPLAY"], env["DISPLAY"]), ("desk", ":2"))
            for key in ("DARLING_PROFILE", "DARLING_ROOTLESS", "LD_LIBRARY_PATH", "LD_PRELOAD"):
                self.assertNotIn(key, env)

    def test_refuses_mismatched_service_credentials(self):
        runtime.check_identity()
        with patch.object(runtime.os, "getuid", return_value=os.getuid()+1):
            with self.assertRaisesRegex(runtime.RuntimeUnavailable, "matching desktop account"):
                runtime.check_identity()

    def test_closed_on_wrong_status(self):
        self.assertFalse(runtime.check_status(self.facts))
        for data in (None, [], {}, {**self.facts, "schema": True}, {**self.facts, "schema": 2},
                     {**self.facts, "container": {"running": True, "mode": "root"}}):
            with self.assertRaises(runtime.RuntimeUnavailable):
                runtime.check_status(data)
        for field, key, value in (("mode", "selected", "rootless"), ("mode", "privilege", "privileged"),
                                  ("prefix", "path", "/other"), ("prefix", "error", "bad"),
                                  ("prefix", "state", "uninitialized"), ("darling", "setuid", True),
                                  ("image", "slices", ["x86_64"]), ("image", "slices", "arm64"),
                                  ("image", "exists", False), ("image", "path", "/other")):
            with self.subTest(key=key), patch.dict(self.facts[field], {key: value}):
                with self.assertRaises(runtime.RuntimeUnavailable):
                    runtime.check_status(self.facts)

    def test_zombie_awaiting_chroot_reaper_has_exited(self):
        pid = os.fork()
        if not pid:
            os._exit(0)
        try:
            os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
            self.facts["container"] = {"running": True, "mode": None, "pid": pid}
            self.assertFalse(runtime.check_status(self.facts))
        finally:
            os.waitpid(pid, 0)

    def test_live_server_requires_same_user_executable_and_namespaces(self):
        self.facts["container"] = {"running": True, "mode": None, "pid": os.getpid()}
        # An actual running process owned by us is insufficient on its own.
        with self.assertRaises(runtime.RuntimeUnavailable):
            runtime.check_status(self.facts)
        self.launcher.parent.mkdir()
        self.launcher.with_name("darlingserver").symlink_to(sys.executable)
        self.assertTrue(runtime.check_status(self.facts))
        for field, value in (("pid", True), ("pid", -1), ("mode", "root"), ("mode", "rootless")):
            with patch.dict(self.facts["container"], {field: value}), self.assertRaises(runtime.RuntimeUnavailable):
                runtime.check_status(self.facts)

    def test_probe_does_not_accept_special_files_or_root(self):
        with patch.object(runtime.subprocess, "Popen", side_effect=AssertionError("started launcher")):
            self.fixture("exit 0")
            with patch.object(runtime.os, "geteuid", return_value=0), self.assertRaises(runtime.RuntimeUnavailable):
                runtime.probe(runtime.environment())
            self.launcher.chmod(0o4755)
            with self.assertRaises(runtime.RuntimeUnavailable):
                runtime.probe(runtime.environment())
            self.launcher.chmod(0o755)
            self.prefix.symlink_to(self.root)
            with self.assertRaises(runtime.RuntimeUnavailable):
                runtime.probe(runtime.environment())

    def test_untrusted_output(self):
        for body in ("echo /private/path", "exit 1", "head -c 70000 /dev/zero"):
            self.fixture(body)
            with self.assertRaises(runtime.RuntimeUnavailable) as error:
                runtime.read_status(runtime.environment())
            self.assertNotIn("/private/path", str(error.exception))

    def test_explicit_launch(self):
        self.fixture('test "$1:$2:$DARLING_NONROOT" = status:--json:1 || exit 1\n'
                     "cat <<'JSON'\n" + json.dumps(self.facts) + "\nJSON\n")
        for binary in (self.root / "bin/darlingserver", self.image / "usr/libexec/darling/mldr"):
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.touch(mode=0o700)
        bundle = self.root / "Test $(false).app"
        binary = bundle / "Contents/MacOS/Demo"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 0, 0, 0, 0))
        binary.chmod(0o700)
        (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Demo"}))
        with patch.object(runtime.os, "execve") as launch:
            runtime.run("shutdown")
            launch.assert_not_called()
            runtime.run("launch", bundle)
            launch.assert_called_once_with(str(self.launcher), [str(self.launcher), "exec", str(binary)],
                                           runtime.environment())
        self.assertFalse(self.prefix.exists())
        with patch.object(runtime, "probe", side_effect=AssertionError("started launcher")):
            runtime.run("inspect", bundle)
            with self.assertRaises(runtime.BundleError):
                runtime.run("launch", self.root / "archive.dmg")


if __name__ == "__main__":
    unittest.main()
