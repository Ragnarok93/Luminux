#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Actions checks of the shared, read-only Mac bundle inspector."""
import io
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
from darwin_bundle import BundleError, inspect_bundle, mac_arm64, validate

ARM = 0x0100000C
INTEL = 0x01000007


def thin(*commands, cpu=ARM):
    data = b"".join(commands)
    return struct.pack("<8I", 0xFEEDFACF, cpu, 0, 2, len(commands), len(data), 0, 0) + data


def fat(image, wide, length=None):
    intel = thin(dylib(b"@rpath/IntelOnly.framework/IntelOnly"), cpu=INTEL)
    fmt = struct.Struct(">IIQQII" if wide else ">IIIII")
    table = struct.pack(">II", 0xCAFEBABF if wide else 0xCAFEBABE, 2)
    extra = [0] if wide else []
    table += fmt.pack(INTEL, 0, 128, len(intel), 0, *extra)
    table += fmt.pack(ARM, 0, 256, len(image) if length is None else length, 0, *extra)
    return (table.ljust(128, b"\0") + intel).ljust(256, b"\0") + image


def dylib(path, kind=12, flags=None):
    start = 24 if flags is None else 28
    width = (start + len(path) + 8) & ~7
    header = struct.pack("<6I", kind, width, start, 0 if flags is None else 0x1A741800, 0, 0)
    if flags is not None:
        header += struct.pack("<I", flags)
    return (header + path).ljust(width, b"\0")


class DarwinBundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.root / "Fixture.app"
        self.binary = self.app / "Contents/MacOS/Fixture"
        self.binary.parent.mkdir(parents=True)
        self.info = self.app / "Contents/Info.plist"
        self.info.write_bytes(plistlib.dumps({"CFBundleExecutable": "Fixture"}))

    def test_dependencies_are_read_without_execution(self):
        image = thin(dylib(b"@rpath/Metal.framework/Metal", 0x80000018),
                     dylib(b"/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit"),
                     dylib(b"/System/Library/PrivateFrameworks/Private.framework/Private", flags=1),
                     dylib(b"@rpath/Metal.framework/Metal", 0x8000001F),
                     dylib(b"@rpath/Optional.framework/Optional", 0x80000018),
                     dylib(b"@loader_path/F.framework/Frameworks/Cocoa.framework/Cocoa", 0x80000023),
                     dylib(b"/usr/lib/libSystem.B.dylib"), dylib(b"@rpath/Ignore.framework/Ignore", 13),
                     dylib(b"/private/<script>.framework/Bad"), struct.pack("<II", 0x99, 8))
        for data in (image, fat(image, False), fat(image, True)):
            self.binary.write_bytes(data)
            with patch("subprocess.Popen", side_effect=AssertionError("ran imported code")):
                self.assertTrue(mac_arm64(io.BytesIO(data)))
                self.assertEqual(validate(self.app), "Fixture")
                self.assertEqual(inspect_bundle(self.app),
                                 (("AppKit.framework", "Cocoa.framework", "Metal.framework"),
                                  ("Optional.framework", "Private.framework")))
            self.assertEqual(self.binary.read_bytes(), data)

    def test_bad_command_tables(self):
        command = dylib(b"/System/Library/Frameworks/Foo.framework/Foo")
        image = thin(command)
        for invalid in (fat(image, False, 32), fat(image, True, len(image) + 1),
                        thin(cpu=INTEL), image[:-1], thin(struct.pack("<II", 12, 0)),
                        thin(struct.pack("<II", 12, 9) + b"X"),
                        thin(struct.pack("<II", 12, 8)), thin(struct.pack("<II", 12, 40)),
                        thin(command[:8] + struct.pack("<I", 8) + command[12:]),
                        thin(command[:24] + b"X" * (len(command) - 24)),
                        thin(command * 2), thin(*([struct.pack("<II", 0, 8)] * 8193))):
            self.binary.write_bytes(invalid)
            with self.subTest(size=len(invalid)), self.assertRaises(BundleError):
                inspect_bundle(self.app)

    def test_links_stay_in_contents(self):
        self.binary.write_bytes(thin())
        self.assertEqual(inspect_bundle(self.app), ((), ()))
        for entry in (self.info, self.binary):
            outside = self.root / entry.name
            entry.rename(outside)
            entry.symlink_to(outside)
            with self.assertRaises(BundleError):
                inspect_bundle(self.app)
            entry.unlink()
            outside.rename(entry)
        self.binary.rename(self.binary.with_name("real"))
        self.binary.symlink_to("real")
        self.assertEqual(validate(self.app), "Fixture")

    def test_invalid_plist(self):
        for data in (b"<?xml version='1.0'?><plist>", b"x" * (2**20 + 1),
                     plistlib.dumps({"CFBundleExecutable": "../escape"})):
            self.info.write_bytes(data)
            with self.assertRaises(BundleError):
                inspect_bundle(self.app)


if __name__ == "__main__":
    unittest.main()
