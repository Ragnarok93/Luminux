#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline policy/transport regressions. Real editor assertions live in the Store job."""
import hashlib
import tarfile
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(PROJECT / "ci/artcraft-catalog.py"))
API = BUILD["API"]["sync"].__globals__


class Delivery(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.tmp / "data"
        self.bin = self.tmp / "usr/bin"
        self.bin.mkdir(parents=True)
        self.key = "photocraft"
        self.publisher = self.bin / self.key
        self.publisher.write_bytes(b"original")
        self.version = "0.25.0-1"
        self.candidate = self.tmp / self.key
        self.candidate.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(512))
        self.original = self.candidate.read_bytes()
        (self.tmp / "NOTICE.txt").write_text("Test")
        (self.tmp / "inventory.json").write_text("{}")
        bundle = self.tmp / "editor.gz"
        BUILD["bundle"](self.key, self.tmp, self.tmp, bundle)
        self.row = dict(key=self.key, version=self.version, publisher=API["digest"](self.publisher),
                        editor=API["digest"](self.candidate), size=len(self.original),
                        archive=API["digest"](bundle), packed=bundle.stat().st_size,
                        asset="editor.gz", protocol="cutefish-main-menu-v1")
        BUILD["test_catalog"](self.row, self.tmp)
        self.catalog = self.tmp / "artcraft_catalog.json"
        self.folder = self.root / self.key
        self.active = self.folder / "active.json"
        self.enabled = True
        self.enterContext(patch.dict(API, ROOT=self.root, BIN=self.bin,
            CATALOG_URL=self.catalog.as_uri(), ASSETS=self.tmp.as_uri() + "/",
            PUBLIC_KEY=(self.tmp / "catalog.pem").read_bytes(),
            installed=lambda key: self.version if key == self.key else None,
            allowed=lambda key: self.enabled))
        self.enterContext(patch.dict(os.environ, WAYLAND_DISPLAY="cutefish-0"))

    def test_lifecycle(self):
        self.enabled = False
        API["sync"]()
        self.assertFalse(self.active.exists())
        self.enabled = True
        API["sync"]()
        path = Path(API["choose"](self.key))
        self.assertEqual(path.read_bytes(), self.original)
        first = path.stat().st_mtime_ns
        with patch.dict(API, get=lambda *_: self.fail("unnecessary download")):
            API["sync"]()
            self.assertEqual(API["choose"](self.key), str(path))
        self.enabled = False
        self.assertIsNone(API["choose"](self.key))
        self.enabled = True
        path.write_bytes(b"changed" + self.original[7:])
        self.assertIsNone(API["choose"](self.key))
        API["sync"](True)
        self.assertEqual(Path(API["choose"](self.key)).read_bytes(), self.original)
        self.assertGreaterEqual(path.stat().st_mtime_ns, first)
        self.version = "0.26.0-1"
        self.assertIsNone(API["choose"](self.key))
        with patch.dict(API, get=lambda *_: self.fail("same executable was downloaded again")):
            API["sync"]()
            self.assertEqual(API["choose"](self.key), str(path))
        self.publisher.write_bytes(b"changed")
        API["sync"]()
        self.assertFalse(self.active.exists())
        self.assertEqual(self.publisher.read_bytes(), b"changed")
        self.version = "0.25.0-1"
        self.publisher.write_bytes(b"original")
        API["sync"]()
        self.assertTrue(self.active.is_file())
        self.version = None
        API["sync"]()
        self.assertFalse(path.exists())
        self.assertFalse(self.active.exists())

    def test_authentication_and_recovery(self):
        saved = self.catalog.read_bytes()
        envelope = json.loads(saved)
        envelope["payload"] = "e30="
        self.catalog.write_text(json.dumps(envelope))
        API["sync"]()
        self.assertFalse(self.active.exists())
        self.catalog.write_bytes(saved)
        API["sync"]()
        self.catalog.unlink()
        API["sync"](True)
        self.assertIsNotNone(API["choose"](self.key))
        self.publisher.write_bytes(b"changed")
        self.assertIsNone(API["choose"](self.key))
        API["sync"]()
        self.assertFalse(self.active.exists())

    def test_catalog_rollback(self):
        with patch.object(BUILD["time"], "time", return_value=1001):
            BUILD["test_catalog"](self.row, self.tmp)
        API["PUBLIC_KEY"] = (self.tmp / "catalog.pem").read_bytes()
        API["sync"]()
        self.assertEqual(API["catalog"](False)["generation"], 1001)
        verified = (self.root / "catalog.json").read_bytes()
        with patch.object(BUILD["time"], "time", return_value=1000):
            BUILD["test_catalog"](self.row, self.tmp)
        # Both catalogs pass their own signature verification here. Isolate
        # the monotonic generation gate from key rotation.
        verify = API["verify"]
        previous = API["PUBLIC_KEY"]
        def signed(raw):
            key = previous if raw == verified else (self.tmp / "catalog.pem").read_bytes()
            with patch.dict(API, PUBLIC_KEY=key):
                return verify(raw)
        with patch.dict(API, verify=signed):
            self.assertEqual(API["catalog"](True)["generation"], 1001)
            self.assertEqual((self.root / "catalog.json").read_bytes(), verified)

    def test_bad_tar_member(self):
        bundle = self.tmp / "editor.gz"
        with tarfile.open(bundle, "w:gz") as tar:
            tar.add(self.candidate, arcname="../escaped")
        self.row.update(archive=API["digest"](bundle), packed=bundle.stat().st_size)
        BUILD["test_catalog"](self.row, self.tmp)
        API["PUBLIC_KEY"] = (self.tmp / "catalog.pem").read_bytes()
        API["sync"]()
        self.assertFalse(self.active.exists())
        self.assertFalse((self.folder / "escaped").exists())
        self.assertEqual(self.publisher.read_bytes(), b"original")

    def test_download_tamper(self):
        bundle = self.tmp / "editor.gz"
        valid = bundle.read_bytes()
        bundle.write_bytes(b"X" + valid[1:])
        API["sync"]()
        self.assertFalse(self.active.exists())
        self.assertEqual(self.publisher.read_bytes(), b"original")
        bundle.write_bytes(valid)
        API["sync"](True)
        self.assertIsNotNone(API["choose"](self.key))
        path = Path(API["choose"](self.key))
        path.unlink()
        path.symlink_to(self.candidate)
        self.assertIsNone(API["choose"](self.key))
        API["sync"](retry=self.key)
        self.assertEqual(Path(API["choose"](self.key)).read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
