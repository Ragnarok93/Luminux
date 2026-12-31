#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the one-release guest snapshot, including a real SquashFS round trip."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

assets = Path(__file__).resolve().parents[1] / "app/src/main/assets"
sys.path.insert(0, sys.argv.pop(1) if len(sys.argv) > 1 else str(assets))
import kvm_payload as payload

ELF = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(44)


class Snapshot(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.dest = self.base / "app.sqfs"
        self.root = self.base / "store"
        self.enterContext(patch.object(payload.tools, "ROOT", self.root))

    def install(self, key):
        folder = self.root / key
        release = folder / ("release-" + "a"*32)
        path = release / payload.PROGRAMS[key]
        path.parent.mkdir(parents=True)
        path.write_bytes(ELF)
        path.chmod(0o700)
        if key != "codex":
            (path.parent / "resources").mkdir()
            (path.parent / "resources/app.asar").write_bytes(b"archive")
        (release / ".luminux-managed").write_text(key)
        (release / "excluded").write_text("private")
        record = dict(version="1.2.3", exe=payload.PROGRAMS[key], release=release.name,
                      digest="a"*(128 if key in ("codex", "freebuff-desktop") else 64))
        (folder / "state.json").write_text(json.dumps(record))
        return path

    def test_round_trip(self):
        self.assertEqual(payload.available(), {})
        for key in payload.PROGRAMS:
            program = self.install(key)
            self.assertIn(key, payload.available())
            if key == "codex":
                (program.parent / "unrelated").write_text("private")
            payload.build(key, self.dest)
            out = self.base / key
            subprocess.run(["unsquashfs", "-no-progress", "-processors", "1", "-d", out,
                            self.dest], stdout=subprocess.DEVNULL, check=True)
            self.assertEqual((out / program.name).read_bytes(), ELF)
            files = {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()}
            self.assertEqual(files, {program.name} if key == "codex" else {program.name, "resources/app.asar"})
            self.dest.unlink()

    def test_never_follow_links_or_replace_destinations(self):
        exe = self.install("chatgpt")
        entry = exe.parent / "other"
        self.dest.write_text("keep")
        with self.assertRaises(FileExistsError):
            payload.build("chatgpt", self.dest)
        self.assertEqual(self.dest.read_text(), "keep")
        self.dest.unlink()
        for create in (lambda: entry.symlink_to(self.base), lambda: os.mkfifo(entry),
                       lambda: os.link(exe, entry)):
            create()
            with self.assertRaises((ValueError, OSError)):
                payload.build("chatgpt", self.dest)
            self.assertFalse(self.dest.exists())
            entry.unlink()
        release = next((self.root / "chatgpt").glob("release-*"))
        moved = release.rename(self.base / "moved")
        release.symlink_to(moved)
        self.assertEqual(payload.available(), {})

    def test_reject_unmanaged_malformed_and_oversized(self):
        exe = self.install("codex")
        with patch.object(payload, "LIMIT", 8), self.assertRaises(ValueError):
            payload.build("codex", self.dest)
        exe.write_bytes(b"fake")
        self.assertEqual(payload.available(), {})
        exe.write_bytes(ELF)
        (next((self.root / "codex").glob("release-*")) / ".luminux-managed").unlink()
        self.assertEqual(payload.available(), {})
        with self.assertRaises(ValueError):
            payload.build("../codex", self.dest)
        self.assertFalse(self.dest.exists())


if __name__ == "__main__":
    unittest.main()
