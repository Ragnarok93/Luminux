#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the promotion gate with inert fixtures and no release credentials."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

GATE = runpy.run_path(str(Path(__file__).with_name("artcraft-promote.py")))["approve"].__globals__


def digest(b):
    return hashlib.sha256(b).hexdigest()


class Approval(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.package = self.tmp / "approval.zip"
        self.dest = self.tmp / "assets"
        self.dest.mkdir()
        self.key = "photocraft"
        self.build = b"candidate"*32
        self.sources = b"source"*32
        self.ref = dict(revision="b"*40, id=11, run=95, sha256="0"*64)
        screenshots = {f"debian-cutefish-native-artcraft-store-{mode}-wayland-{self.key}-{phase}.png": "a"*64
                       for mode in ("chroot", "proot")
                       for phase in ("01-original", "02-integrated", "03-file", "05-command", "store-03-open")}
        self.row = dict(captures=screenshots, key=self.key, revision=self.ref["revision"], run=95, deb="a"*64,
                        source="0"*40, framework="1"*40, version="0.25.0-1", asset="editor.gz",
                        editor="c"*64, publisher="d"*64, size=4096, packed=len(self.build),
                        archive=digest(self.build), source_sha256=digest(self.sources), protocol="cutefish-main-menu-v1")
        self.data = {
            "actions/runs/95": dict(path=".github/workflows/editor-store.yml", head_sha=self.ref["revision"],
                                    head_repository={"full_name": GATE["REPO"]}, head_branch="main", event="schedule"),
            "actions/runs/95/jobs?per_page=100": dict(jobs=[dict(name=n, conclusion="success")
                                                            for n in ("select", "policy", "editor (photocraft)")]),
            "actions/artifacts/11": dict(name="Reviewed-input-photocraft", expired=False, workflow_run={"id": 95}),
        }
        self.enterContext(patch.dict(os.environ, GITHUB_RUN_ID="20", GITHUB_RUN_ATTEMPT="1"))
        self.enterContext(patch.dict(GATE, OUTPUT=self.dest, github=self.data.__getitem__, gh=self.download))
        self.seal()

    def seal(self):
        with zipfile.ZipFile(self.package, "w") as z:
            z.writestr("editor.gz", self.build)
            z.writestr("source.tar.gz", self.sources)
            z.writestr("row.json", json.dumps(self.row))
        self.ref["sha256"] = digest(self.package.read_bytes())
        self.data["actions/artifacts/11"]["digest"] = "sha256:" + self.ref["sha256"]

    def download(self, *args, stdout):
        self.assertEqual(args, ("api", "repos/Ragnarok93/Luminux/actions/artifacts/11/zip"))
        stdout.write(self.package.read_bytes())

    def test_valid_pair(self):
        result = GATE["approve"](self.key, self.ref)
        self.assertEqual(result["asset"], "editors-20.1/photocraft-0.25.0-1-arm64.tar.gz")
        self.assertEqual(result["artifact"], self.ref["sha256"])
        self.assertEqual((self.dest / "photocraft-0.25.0-1-source.tar.gz").read_bytes(), self.sources)

    def test_wrong_run_and_missing_tests(self):
        run = self.data["actions/runs/95"]
        for fields in [dict(event="pull_request"), dict(head_sha="e"*40), dict(head_branch="other")]:
            with patch.dict(run, fields), self.assertRaises(ValueError):
                GATE["approve"](self.key, self.ref)
        self.data["actions/runs/95/jobs?per_page=100"]["jobs"][-1]["conclusion"] = "failure"
        with self.assertRaises(ValueError):
            GATE["approve"](self.key, self.ref)

    def test_corrupt_zip_and_source(self):
        self.package.write_bytes(b"tamper")
        with self.assertRaisesRegex(ValueError, "Changed archive"):
            GATE["approve"](self.key, self.ref)
        self.sources += b"changed"
        self.seal()
        with self.assertRaisesRegex(ValueError, "digest"):
            GATE["approve"](self.key, self.ref)

    def test_failed_catalog_change_restores_last_index(self):
        current = self.tmp / "catalog.json"
        current.write_text("replacement")
        self.enterContext(contextlib.chdir(self.tmp))
        release = dict(assets=[dict(name="catalog.json", id=201),
                               dict(name="editors-20.1.json", id=202, state="uploaded",
                                    digest="sha256:" + digest(current.read_bytes()))])
        calls = []
        def rename(identifier, name):
            calls.append((identifier, name))
            if identifier == 202:
                raise subprocess.CalledProcessError(1, "gh")
        with patch.dict(GATE, gh=lambda *args: None, github=lambda _: release, rename=rename):
            with self.assertRaises(subprocess.CalledProcessError):
                GATE["replace_catalog"](120)
        self.assertEqual(calls, [(201, "backup-120.json"), (202, "catalog.json"), (201, "catalog.json")])


if __name__ == "__main__":
    unittest.main()
