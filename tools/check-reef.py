#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Actions checks of the guest Reef handler. Never execute imported programs."""
import importlib.util
import io
import os
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app/src/main/assets"))
spec = importlib.util.spec_from_file_location("reef", ROOT / "app/src/main/assets/cutefish-reef.py")
reef = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reef)
ARM = 0x0100000C
INTEL = 0x01000007
INFO = plistlib.dumps({"CFBundleExecutable": "Test App"}, fmt=plistlib.FMT_BINARY)
APP = "Test App.app/Contents/"


def executable(cpu):
    return struct.pack("<IIIIIIII", 0xFEEDFACF, cpu, 0, 2, 0, 0, 0, 0)


class Reef(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        reef.APPS = self.root / "Applications"
        reef.ICD = self.root / "guest-vk.json"

    def test_architecture(self):
        for magic, layout in [(0xCAFEBABE, ">IIIII"), (0xCAFEBABF, ">IIQQII")]:
            header = struct.pack(">II", magic, 1) + struct.pack(layout, ARM, 0, 64, 32, 0, *([0] if magic & 1 else []))
            fat = header.ljust(64, b"\x00")
            self.assertTrue(reef.mac_arm64(io.BytesIO(fat + executable(ARM))))
            for invalid in [fat, fat + executable(INTEL), executable(INTEL), b"\x7fELF", b""]:
                self.assertFalse(reef.mac_arm64(io.BytesIO(invalid)))

    def archive(self, cpu=ARM, extra=None, link_target="Versions/A"):
        path = self.root / "test.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(APP + "Info.plist", INFO)
            archive.writestr(APP + "MacOS/Test App", executable(cpu))
            archive.writestr(APP + "Frameworks/Versions/A/Test", b"file")
            link = zipfile.ZipInfo(APP + "Frameworks/Current")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            archive.writestr(link, link_target)
            if extra:
                archive.writestr(extra, b"other")
        return path

    def test_zip_import(self):
        archive = self.archive()
        with patch.object(reef.subprocess, "Popen", side_effect=AssertionError("archive was executed")):
            path = reef.import_bundle(archive)
        self.assertEqual(path, reef.APPS / "Test App.app")
        self.assertEqual((path / "Contents/Frameworks/Current/Test").read_bytes(), b"file")
        self.assertTrue(os.access(path / "Contents/MacOS/Test App", os.X_OK))
        with self.assertRaises(reef.BundleError):
            reef.import_bundle(archive)
        self.assertEqual((path / "Contents/Info.plist").read_bytes(), INFO)
        self.assertEqual(list(reef.APPS.iterdir()), [path])

    def test_bad_archive_is_rolled_back(self):
        for options in [dict(cpu=INTEL), dict(extra="../escape"), dict(extra=APP + "../../../escape"),
                        dict(extra="Other.app/Contents/file"), dict(link_target="/etc"),
                        dict(link_target="../../../../outside")]:
            with self.subTest(options=options), self.assertRaises(reef.BundleError):
                reef.import_bundle(self.archive(**options))
            self.assertEqual(list(reef.APPS.iterdir()), [])
            self.assertFalse((self.root / "escape").exists())

    def test_disk_image_stream(self):
        path = self.root / "Download.dmg"
        path.touch()
        listing = (f"Path = Disk/{APP}Info.plist\nSize = {len(INFO)}\n\n"
                   f"Path = Disk/{APP}MacOS/Test App\nSize = 32\nMethod = \n\n")
        with patch.object(reef, "seven_zip", side_effect=[
                io.BytesIO(listing.encode()), io.BytesIO(INFO + executable(ARM))]) as seven:
            self.assertEqual(reef.import_bundle(path), reef.APPS / "Test App.app")
            seven.assert_called_with("x", path, "-so", "-i!Disk/Test App.app")

    def test_apfs_terminated_link(self):
        path = self.root / "Apple.dmg"
        path.touch()
        for payload in [b"../Info.plist\0bad", b"../Info.plist\0\0", b"../Info.plist\0"]:
            listing = (f"Path = Disk/{APP}Info.plist\nSize = {len(INFO)}\n\n"
                       f"Path = Disk/{APP}MacOS/Test App\nSize = 32\n\n"
                       f"Path = Disk/{APP}MacOS/metadata\nSize = {len(payload)}\nMode = lrwxr-xr-x\n")
            with patch.object(reef, "seven_zip", side_effect=[
                    io.BytesIO(listing.encode()), io.BytesIO(INFO + executable(ARM) + payload)]):
                if payload == b"../Info.plist\0":
                    app = reef.import_bundle(path)
                    self.assertTrue((app / "Contents/MacOS/metadata").samefile(app / "Contents/Info.plist"))
                else:
                    with self.assertRaises(reef.BundleError):
                        reef.import_bundle(path)

    def test_internal_framework_links(self):
        steps = []
        app = reef.import_bundle(self.archive(link_target="../Info.plist"), steps.append)
        link = app / "Contents/Frameworks/Current"
        self.assertTrue(link.samefile(app / "Contents/Info.plist"))
        self.assertEqual(steps, sorted(set(steps)))
        self.assertTrue(steps)
        with self.assertRaises(reef.AlreadyInstalled) as err:
            reef.import_bundle(self.archive())
        self.assertEqual(err.exception.app, app)

    def test_destination_collision(self):
        reef.APPS.mkdir()
        other = reef.APPS / "Test App.app"
        other.write_text("Keep me")
        with self.assertRaises(reef.BundleError) as conflict:
            reef.import_bundle(self.archive())
        self.assertNotIsInstance(conflict.exception, reef.AlreadyInstalled)
        self.assertEqual(other.read_text(), "Keep me")
        other.unlink()
        other.symlink_to("/missing")
        with self.assertRaises(reef.BundleError) as conflict:
            reef.import_bundle(self.archive())
        self.assertNotIsInstance(conflict.exception, reef.AlreadyInstalled)
        self.assertTrue(other.is_symlink())

    def test_runtime_diagnostics(self):
        line = b"reef: library not loaded: /System/Library/Frameworks/Kerberos.framework/Versions/A/Kerberos"
        self.assertEqual(reef.missing_framework(b"prefix\n" + line), "Kerberos.framework")
        self.assertIsNone(reef.missing_framework(line.replace(b"Kerberos", b"<x>")))
        self.assertIsNone(reef.missing_framework(line.replace(b"/System", b"/home/user")))
        self.assertIsNone(reef.missing_framework(b"unrelated application log"))

    def test_error_dialog_returns_zero(self):
        lib = b"/System/Library/Frameworks/Kerberos.framework/Versions/A/Kerberos"
        diagnostic = b"reef: library not loaded: " + lib
        report = b"absent libraries: 1\n    " + lib + b": not found\n\nsymbols: 0 strong, 0 weak\n"
        args = ["reef", "/Applications/Office.app", "/private/document.odt"]
        problems = []
        with patch.object(reef.subprocess, "Popen") as scan:
            check = scan.return_value.__enter__.return_value
            check.wait.return_value = 0
            check.stdout.read.return_value = report
            self.assertEqual(reef.launch_status(0, b"", args, {}, problems), 0)
            self.assertEqual(reef.launch_status(0, diagnostic, args, {}, problems), 0)
            diagnostic += b"\n  referenced from /Applications/Office.app/Contents/Frameworks/libmergedlo.dylib\n"
            self.assertEqual(reef.launch_status(-9, diagnostic, args, {}, problems), -9)
            scan.assert_not_called()
            self.assertFalse(problems)
            self.assertEqual(reef.launch_status(0, diagnostic, args, {}, problems), 1)
            self.assertEqual(problems, ["Kerberos.framework"])
            self.assertEqual(scan.call_args.args[0][-3:], [str(reef.REEF), "--list-missing", args[1]])
            problems.clear()
            for other in (b"", report.replace(b"Kerberos", b"Other"),
                          b"absent libraries: 0\n\nsymbols: 1\n    " + lib + b"\n"):
                check.stdout.read.return_value = other
                self.assertEqual(reef.launch_status(0, diagnostic, args, {}, problems), 0)
            check.stdout.read.return_value = report
            check.wait.return_value = 124
            self.assertEqual(reef.launch_status(0, diagnostic, args, {}, problems), 0)
            self.assertFalse(problems)

    def test_mac_first_and_one_time_fallback(self):
        app = reef.import_bundle(self.archive()).rename(self.root / "LibreOffice.app")
        doc = self.root / "notes.odt"
        doc.touch()
        core, widgets = Mock(), Mock()
        box = widgets.QMessageBox
        find, close = object(), object()
        box.return_value.addButton.side_effect = [find, close, find, close]
        box.return_value.clickedButton.side_effect = [close, find]
        start = core.QProcess.startDetached
        start.return_value = (True, 123)
        qt = {"PyQt6.QtWidgets": widgets, "PyQt6.QtCore": core}
        failure = (1, True)
        # Same filename, success with incidental stderr, generic failure,
        # signal, decline, accept, then a successful Mac retry after updating.
        outcomes = iter((failure, (0, True), (1, False), (-9, True), failure, failure, (0, False)))

        def run(cmd, env, problems):
            self.assertEqual(cmd[1:], [str(app), str(doc)])
            code, framework = next(outcomes)
            if framework:
                problems.append("Kerberos.framework")
            return code

        with patch.dict("sys.modules", qt), patch.object(reef, "report") as report, \
                patch.object(reef, "graphics", return_value=("software", {})), \
                patch.object(reef, "run_reef", side_effect=run) as mac, \
                patch.object(os, "access", return_value=True):
            self.assertEqual(reef.launch(app, [str(doc)], False), 1)
            box.assert_not_called()
            app = app.rename(self.root / "Renamed.app")
            info = app / "Contents/Info.plist"
            info.write_bytes(plistlib.dumps({"CFBundleExecutable": "Test App",
                                              "CFBundleIdentifier": "org.libreoffice.script"}))
            for code in (0, 1, 1):
                self.assertEqual(reef.launch(app, [str(doc)], False), code)
                box.assert_not_called()
            self.assertEqual(reef.launch(app, [str(doc)], False), 1)
            report.assert_called_with("framework")
            box.return_value.setDefaultButton.assert_called_once_with(close)
            box.return_value.setEscapeButton.assert_called_once_with(close)
            start.assert_not_called()
            self.assertEqual(reef.launch(app, [str(doc)], False), 1)
            self.assertEqual(reef.launch(app, [str(doc)], False), 0)
            report.assert_called_with("closed", "software")
            self.assertEqual(mac.call_count, 7)
            start.assert_called_once_with("/tmp/luminux-store", ["--reef-libreoffice"])

    def test_link_chains_cannot_escape(self):
        for first, second in (("Loop", "Current"), ("../..", "Current/../outside"),
                              ("/tmp", "Current"), ("Versions/A", "../../..")):
            archive = self.archive(link_target=first)
            with zipfile.ZipFile(archive, "a") as items:
                link = zipfile.ZipInfo(APP + "Frameworks/Loop")
                link.create_system = 3
                link.external_attr = 0o120777 << 16
                items.writestr(link, second)
            with self.subTest(first=first, second=second), self.assertRaises(reef.BundleError):
                reef.import_bundle(archive)
            self.assertEqual(list(reef.APPS.iterdir()), [])

    def test_bad_dmg(self):
        path = self.root / "Bad.DmG"
        path.touch()
        for listing in [b"Path = file\nPath = file\n", b"Path = malformed\nSize = -1\n",
                        b"Path = Disk/Test.app/Contents/Info.plist\nSize = 20\nMethod = \n\n"]:
            with self.subTest(listing=listing), patch.object(reef, "seven_zip", side_effect=[
                    io.BytesIO(listing), io.BytesIO(b"short")]), self.assertRaises(reef.BundleError):
                reef.import_bundle(path)
            self.assertEqual(list(reef.APPS.iterdir()), [])

    def test_launch_identity(self):
        app = reef.import_bundle(self.archive()).rename(self.root / "Other Name.app")
        document = self.root / "Example.txt"
        document.touch()
        with patch.dict(os.environ, {}, clear=True):
            cmd, identifier = reef.reef_command(app, ["--launch-items", str(document), "https://example.invalid/"])
            self.assertIsNone(identifier)
            self.assertEqual(cmd, [str(Path.home() / ".local/share/cutefish-reef/bin/Test App"),
                                   str(app), str(document)])
            for mode in ("private", "shared"):
                os.environ["LUMINUX_PIDS"] = mode
                self.assertEqual(reef.reef_command(app, []), (["/usr/bin/reef", str(app)], None))
        # Reject paths which are not individual executable names.
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "../x"}))
        with self.assertRaises(reef.BundleError):
            reef.reef_command(app, [])

    def test_driver_policy(self):
        with patch.dict(os.environ, {"LD_LIBRARY_PATH": "/opt/private", "LIBGL_ALWAYS_SOFTWARE": "1",
                                      "LUMINUX_REEF_GL": "zink", "LUMINUX_REEF_GPU": "adreno"}, clear=True):
            self.assertEqual(reef.graphics(), ("adreno", None))
            reef.ICD.touch()
            reef.ICD.with_suffix(".so").touch()
            for vendor in ["adreno", "xclipse"]:
                os.environ["LUMINUX_REEF_GPU"] = vendor
                route, env = reef.graphics()
                self.assertEqual(route, vendor)
                self.assertNotIn("LD_LIBRARY_PATH", env)
                self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
                self.assertEqual(env["VK_DRIVER_FILES"], str(reef.ICD))
                self.assertEqual(env["GALLIUM_DRIVER"], "zink")
                self.assertEqual(reef.graphics(force_cpu=True)[0], "software")
                for wsi, xclipse in (("noshm", "noshm"), ("noshm,linear", "noshm,linear"),
                                     ("linear", "sw,noshm")):
                    with patch.dict(os.environ, WAYLAND_DISPLAY="cutefish-0", LUMINUX_CLIENT_GL="zink",
                                    MESA_VK_WSI_DEBUG=wsi):
                        expected = "sw" if vendor == "adreno" else xclipse
                        self.assertEqual(reef.graphics()[1]["MESA_VK_WSI_DEBUG"], expected)
                        self.assertNotIn("MESA_VK_WSI_DEBUG", reef.graphics(force_cpu=True)[1])
            with patch.dict(os.environ, LUMINUX_REEF_GPU="xclipse", LUMINUX_CLIENT_GL="zink",
                            MESA_VK_WSI_DEBUG="noshm"):
                self.assertEqual(reef.graphics()[1]["MESA_VK_WSI_DEBUG"], "sw,noshm")
            del os.environ["LUMINUX_REEF_GL"]
            with patch.dict(os.environ, WAYLAND_DISPLAY="cutefish-0", LUMINUX_CLIENT_GL="unverified",
                            __EGL_VENDOR_LIBRARY_FILENAMES="/tmp/luminux-egl.json", MESA_VK_WSI_DEBUG="noshm"):
                route, env = reef.graphics()
                self.assertEqual(route, "xclipse")
                self.assertEqual(env["GALLIUM_DRIVER"], "zink")
                self.assertEqual(env["__EGL_VENDOR_LIBRARY_FILENAMES"], "/tmp/luminux-egl.json")
                self.assertEqual(env["MESA_VK_WSI_DEBUG"], "noshm")
                self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
                self.assertNotIn("__EGL_VENDOR_LIBRARY_FILENAMES", reef.graphics(force_cpu=True)[1])
            self.assertEqual(reef.graphics()[0], "software")
            self.assertEqual(reef.graphics()[1]["LIBGL_ALWAYS_SOFTWARE"], "1")
            del os.environ["LUMINUX_REEF_GPU"]
            self.assertEqual(reef.graphics()[0], "software")

    def test_desktop_entry(self):
        desktop = (ROOT / "tools/desktop.sh").read_text()
        self.assertIn("Exec=/tmp/luminux-reef %f", desktop)
        self.assertIn("MimeType=application/x-apple-app;application/x-apple-diskimage;", desktop)


if __name__ == "__main__":
    unittest.main()
