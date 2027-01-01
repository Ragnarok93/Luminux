#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline regression cases for the isolated release planner."""
import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

TRACK = runpy.run_path(str(Path(__file__).with_name("artcraft-track.py")))
PLAN = TRACK["main"]
GLOBALS = PLAN.__globals__
RELEASES = TRACK["WORKER"]["RELEASES"]
PINS = json.loads(TRACK["PINS"].read_text())


class Tracking(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.metadata = {}
        for key, app in RELEASES.items():
            self.register(key, app, PINS[key]["source"])

    def register(self, key, app, sha):
        asset = app.url.rsplit("/", 1)[1]
        tag = "v" + app.version
        root = TRACK["GH"] + key
        self.metadata[root + "/releases/latest"] = dict(
            tag_name=tag, target_commitish=sha, draft=False, prerelease=False,
            html_url=f"https://github.com/storytold/{key}/releases/tag/{tag}",
            assets=[dict(name=asset, browser_download_url=app.url, state="uploaded",
                         digest="sha256:" + app.sha256, size=app.size)])
        self.metadata[root + "/git/ref/tags/" + tag] = dict(
            ref="refs/tags/" + tag, object=dict(type="commit", sha=sha))
        self.rows.append(dict(Package=key, Architecture="arm64", Version=app.version + "-1",
                              Filename=f"pool/main/{key}/{asset}", SHA256=app.sha256, Size=str(app.size)))

    def plan(self, files, *args):
        output = io.StringIO()
        with patch.dict(GLOBALS, PINS=files[0], CATALOG=files[1], signed_packages=lambda _: self.rows,
                        fetch=lambda url: json.dumps(self.metadata[url])), patch.object(sys, "argv", ["track", *args]), \
                contextlib.redirect_stdout(output):
            PLAN()
        return json.loads(output.getvalue())

    def test_no_change_and_one_changed_editor(self):
        with tempfile.TemporaryDirectory() as folder:
            files = [Path(folder) / TRACK[k].name for k in ("PINS", "CATALOG")]
            for file, name in zip(files, ("PINS", "CATALOG")):
                file.write_bytes(TRACK[name].read_bytes())
            self.assertEqual([], self.plan(files))
            item = RELEASES["photocraft"]._replace(version="9.0.0", size=243191, sha256="2" * 64)
            self.register("photocraft", item, "e" * 40)
            new_pin = dict(PINS["photocraft"], version=item.version, source="e" * 40)
            with patch.dict(GLOBALS, validate_release=lambda *_: new_pin):
                self.assertEqual(["photocraft"], self.plan(files, "--check"))
                self.assertEqual(TRACK["PINS"].read_bytes(), files[0].read_bytes())
                self.assertEqual(TRACK["CATALOG"].read_bytes(), files[1].read_bytes())
                self.assertEqual(["photocraft"], self.plan(files))
            self.assertEqual(json.loads(files[0].read_text()), dict(PINS, photocraft=new_pin))
            catalog = runpy.run_path(str(files[1]))["RELEASES"]
            self.assertEqual(catalog, dict(RELEASES, photocraft=item))
            with patch.dict(TRACK["WORKER"], RELEASES=catalog):
                self.assertEqual([], self.plan(files))

    def test_replaced_ref_and_repacked_unchanged_version(self):
        root = TRACK["GH"] + "anicraft"
        app = RELEASES["anicraft"]
        check = lambda: TRACK["candidate"]("anicraft", app, PINS["anicraft"], self.rows)
        with patch.dict(GLOBALS, fetch=lambda url: json.dumps(self.metadata[url])):
            self.metadata[root + "/git/ref/tags/v" + app.version]["object"]["sha"] = "a" * 40
            with self.assertRaisesRegex(ValueError, "commit does not match"):
                check()
            self.metadata[root + "/releases/latest"]["target_commitish"] = "a" * 40
            with self.assertRaisesRegex(ValueError, "Previously accepted"):
                check()
            self.metadata[root + "/releases/latest"]["assets"][0]["digest"] = "sha256:" + "1" * 64
            with self.assertRaisesRegex(ValueError, "assets disagree"):
                check()

    def test_unreviewed_dependency_changes(self):
        validate = TRACK["SOURCE"]["validate_dependencies"]
        handle = dict(name="raw-window-handle", version="0.6.2")
        for source in ("git+https://example.org/test", "git+https://github.com/storytold/craft-libs?rev=main",
                       "registry+https://github.com/rust-lang/crates.io-index"):
            with self.assertRaisesRegex(ValueError, "dependency source"):
                validate([handle, dict(name="new-package", source=source)])
        with self.assertRaisesRegex(ValueError, "window-handle"):
            validate([handle, dict(name="raw-window-handle", version="0.5.0")])


if __name__ == "__main__":
    unittest.main()
