#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline negative cases for the ARM64 ArtCraft worker."""
import hashlib
import io
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
WORKER = ASSETS / "artcraft.py"
api = runpy.run_path(str(WORKER))
release = api["RELEASES"]["photocraft"]


class Worker(unittest.TestCase):
    def test_release_table(self):
        for slug, app in api["RELEASES"].items():
            self.assertEqual(app.name.lower(), slug)
            self.assertRegex(app.sha256, "^[0-9a-f]{64}$")
            self.assertRegex(app.version, r"^\d+\.\d+\.\d+$")
            self.assertEqual(app.url, f"https://github.com/storytold/{slug}/releases/download/"
                             f"v{app.version}/{slug}-{app.version}-linux-aarch64.deb")
            self.assertTrue(0 < app.size < 512 * 1024**2)

    def test_reject_unlisted_requests(self):
        for slug in ("../photocraft", "photocraft-cli", "photocraft;id", "https://example.com", "other"):
            self.assertEqual(subprocess.run(["python3", "-I", WORKER, "download", slug, "unused"]).returncode, 64)

    def test_refuse_incomplete_or_changed_bytes_before_dpkg(self):
        data = b"expected bytes"
        pin = release._replace(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        space = self.enterContext(patch("shutil.disk_usage"))
        space.return_value.free = 3 * 1024**3
        request = self.enterContext(patch("urllib.request.build_opener")).return_value.open
        inspect = self.enterContext(patch("subprocess.check_output"))
        for i, payload in enumerate((data[:-1], data + b"x", b"x" + data[1:])):
            response = request.return_value = io.BytesIO(payload)
            response.status = 200
            with self.assertRaises(ValueError):
                api["download"]("photocraft", pin, root / str(i))
        inspect.assert_not_called()
        request.side_effect = TimeoutError()
        with self.assertRaises(SystemExit) as failed:
            api["download"]("photocraft", pin, root / "timeout")
        self.assertEqual(failed.exception.code, 101)
        space.return_value.free = 0
        request.reset_mock()
        with self.assertRaises(SystemExit) as failed:
            api["download"]("photocraft", pin, root / "full")
        self.assertEqual(failed.exception.code, 102)
        request.assert_not_called()

    def test_reject_wrong_control_fields(self):
        for fields in (["photocraft-cli"], ["photocraft", "amd64"], ["photocraft", "arm64", "1.0.0"]):
            with patch("subprocess.check_output", side_effect=fields), self.assertRaises(ValueError):
                api["check_package"](Path("fixture.deb"), "photocraft", release)


if __name__ == "__main__":
    unittest.main()
