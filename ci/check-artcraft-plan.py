#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline checks for the signed catalog and changed-editor matrix boundary."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

API = runpy.run_path(str(Path(__file__).with_name("artcraft-plan.py")))
TRACK, CLIENT = API["TRACK"], API["CLIENT"]
GLOBALS = API["selected"].__globals__
RELEASES, PINS = API["RELEASES"], API["PINS"]


def row(key):
    app = RELEASES[key]
    return dict(key=key, version=app.version + "-1", deb=app.sha256, publisher="1"*64,
                editor="2"*64, protocol="cutefish-main-menu-v1", asset="editors-test/app.gz",
                size=1024, packed=512, archive="3"*64)


class Planning(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = self.folder / "plan.json"
        self.index = dict(editors=[row(key) for key in RELEASES])
        self.candidates = {}
        self.digest = Mock(return_value="4"*64)
        self.candidate = Mock(side_effect=lambda key, *_: self.candidates.get(key))
        self.validate = Mock(side_effect=lambda _, app, sha, pin: dict(pin, source=sha, version=app.version))
        self.enterContext(patch.dict(GLOBALS, live_catalog=lambda: self.index, publisher_digest=self.digest))
        self.enterContext(patch.dict(TRACK, candidate=self.candidate, validate_release=self.validate,
                                     signed_packages=lambda _: []))
        for file in ("PINS", "CATALOG"):
            path = self.folder / TRACK[file].name
            path.write_bytes(TRACK[file].read_bytes())
            TRACK[file] = path

    def change(self, key):
        self.candidates[key] = (RELEASES[key]._replace(version="1.2.3", size=123, sha256="8"*64), "9"*40)

    def track(self):
        stdout = io.StringIO()
        with contextlib.chdir(self.folder), patch.object(sys, "argv", ["plan", "track"]), \
                contextlib.redirect_stdout(stdout):
            API["main"]()
        return json.loads(stdout.getvalue())

    def test_signed_index_or_stop(self):
        API["BUNDLE"]["test_catalog"](row("photocraft"), self.folder)
        signed = (self.folder / "artcraft_catalog.json").read_bytes()
        public = (self.folder / "catalog.pem").read_bytes()
        def response(data):
            result = io.BytesIO(data)
            result.status = 200
            return result
        with patch.dict(CLIENT["verify"].__globals__, PUBLIC_KEY=public), \
                patch.dict(CLIENT, get=lambda _: response(signed)):
            self.assertEqual(API["live_catalog"]()["editors"], [row("photocraft")])
            data = json.loads(signed)
            data["payload"] = "e30="
            signed = json.dumps(data).encode()
            with self.assertRaises(subprocess.CalledProcessError):
                API["live_catalog"]()
        with patch.dict(GLOBALS, live_catalog=Mock(side_effect=OSError)):
            with self.assertRaises(OSError):
                self.track()
        self.assertFalse(self.plan.exists())

    def test_same_version_and_reused_executable(self):
        self.assertEqual(self.track(), [])
        self.digest.assert_not_called()
        key = "photocraft"
        self.change(key)
        self.digest.return_value = row(key)["publisher"]
        self.assertEqual(self.track(), [])
        self.validate.assert_not_called()
        self.digest.assert_called_once_with(key, self.candidates[key][0])
        self.index["editors"] = [r for r in self.index["editors"] if r["key"] != key]
        self.assertEqual(self.track(), [key])  # Never reuse another app's executable.

    def test_rollback_and_repack_at_same_version(self):
        first = self.index["editors"][0]
        first["deb"] = "f"*64
        with self.assertRaisesRegex(ValueError, "Replaced"):
            self.track()
        first["version"] = "999.0.0-1"
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.track()

    def test_revalidate_only_one_selected_editor(self):
        for key in ("anicraft", "photocraft"):
            self.change(key)
        self.assertEqual(self.track(), ["anicraft", "photocraft"])
        self.assertEqual(set(json.loads(self.plan.read_text())["anicraft"]), {"pin", "deb", "size"})
        self.candidate.reset_mock()
        API["apply"](self.plan, "anicraft")
        self.candidate.assert_called_once()
        self.assertEqual(self.candidate.call_args.args[0], "anicraft")
        pins = json.loads(TRACK["PINS"].read_text())
        self.assertEqual(pins["photocraft"], PINS["photocraft"])
        self.assertEqual(pins["anicraft"]["source"], "9"*40)
        expected = dict(RELEASES, anicraft=self.candidates["anicraft"][0])
        self.assertEqual(runpy.run_path(str(TRACK["CATALOG"]))["RELEASES"], expected)

    def test_bad_plan_never_writes_or_executes_upload(self):
        self.change("photocraft")
        self.track()
        source = self.plan.read_text()
        original = [TRACK[k].read_bytes() for k in ("PINS", "CATALOG")]
        for text in ('{"unknown": {}}', '{"photocraft": {}, "photocraft": {}}',
                     source.replace('"size": 123', '"size": 123.0'),
                     source.replace("9"*40, "../injected-code"),
                     source.replace("8"*64, "a"*64), source.replace("1.2.3", "9.9.9")):
            self.plan.write_text(text)
            with self.assertRaises(ValueError):
                API["apply"](self.plan)
        self.assertEqual(original, [TRACK[k].read_bytes() for k in ("PINS", "CATALOG")])


if __name__ == "__main__":
    unittest.main()
