#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Guest launcher tests using generated headers and a stub Wine process."""
import importlib.util
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
sys.path.insert(0, str(ASSETS))
spec = importlib.util.spec_from_file_location("windows", ASSETS / "cutefish-windows.py")
windows = importlib.util.module_from_spec(spec)
spec.loader.exec_module(windows)


def image(machine=0xAA64, magic=0x20B, flags=2, sections=1, subsystem=2):
    header = bytearray(512)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 128)
    struct.pack_into("<4sHH12xHHH", header, 128, b"PE\x00\x00", machine, sections, 240, flags, magic)
    struct.pack_into("<H", header, 128 + 24 + 68, subsystem)
    return header


class Windows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        windows.PREFIX = self.root / "prefix"
        windows.STATUS = self.root / "windows.status"
        windows.REEF = str(ASSETS / "cutefish-reef.py")
        self.exe = self.root / "-test $(echo 1) app.EXE"
        self.exe.write_bytes(image())

    def test_machines(self):
        for machine, magic, name in [(0xAA64, 0x20B, "arm64"), (0x8664, 0x20B, "x64"), (0x014C, 0x10B, "x86")]:
            for subsystem in (2, 3):
                self.exe.write_bytes(image(machine, magic, subsystem=subsystem))
                self.assertEqual(windows.pe_arch(self.exe), name)

    def test_reject_non_programs(self):
        offset = image()
        struct.pack_into("<I", offset, 60, 0xffffffff)
        with patch.object(windows.subprocess, "Popen", side_effect=AssertionError("unexpected launch")):
            for data in [b"", b"\x7fELF", image()[:128], image()[:396], offset, image(flags=0x2002),
                         image(flags=0), image(sections=0), image(sections=999), image(subsystem=1),
                         image(machine=0x1C4), image(machine=0x14C), image(magic=0x10B)]:
                self.exe.write_bytes(data)
                with self.assertRaises(windows.WindowsError):
                    windows.run_exe(self.exe, {})

    def test_reject_non_local_inputs(self):
        for path in [Path("--self-test"), Path("../relative.exe"), Path("https://example.invalid/a.exe"),
                     self.root / "unknown.exe", self.root / "test.dll"]:
            with self.assertRaises(windows.WindowsError):
                windows.pe_arch(path)
        alias = self.root / "shortcut.exe"
        alias.symlink_to(self.exe)
        with self.assertRaises(OSError):
            windows.pe_arch(alias)

    def test_software_policy(self):
        with patch.dict(os.environ, {"LD_LIBRARY_PATH": "/opt/private", "WINEPREFIX": "/tmp/foreign",
                                     "WINELOADER": "/tmp/foreign", "HODLL": "other.dll"}, clear=True):
            route, env = windows.graphics(True)
            self.assertEqual(route, "software")
            self.assertEqual(env["LIBGL_ALWAYS_SOFTWARE"], "1")
            self.assertNotIn("LD_LIBRARY_PATH", env)
            self.assertNotIn("WINELOADER", env)
            self.assertEqual(env["WINEPREFIX"], str(windows.PREFIX))
            self.assertEqual(env["HODLL"], "libwow64fex.dll")
            self.assertEqual(env["HODLL64"], "libarm64ecfex.dll")

    def test_windows_driver_selection(self):
        # Exercise the same graphics helper that the APK stages, with
        # temporary driver paths. No hardware or driver loading is implied.
        helper = windows.runpy.run_path(windows.REEF)
        icd = self.root / "guest-vk.json"
        helper["graphics"].__globals__["ICD"] = icd
        icd.touch()
        icd.with_suffix(".so").touch()
        for gpu in ("xclipse", "adreno"):
            with patch.dict(os.environ, {"LUMINUX_REEF_GL": "zink", "LUMINUX_REEF_GPU": gpu}, clear=True), \
                    patch.object(windows.runpy, "run_path", return_value=helper):
                route, env = windows.graphics()
                self.assertEqual(route, gpu)
                self.assertEqual(env["GALLIUM_DRIVER"], "zink")
                self.assertEqual(env["VK_DRIVER_FILES"], str(icd))
                self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
                self.assertEqual(windows.graphics(True)[0], "software")
                os.environ["LUMINUX_REEF_GL"] = "software"
                self.assertEqual(windows.graphics()[0], "software")
                del os.environ["LUMINUX_REEF_GL"]
                os.environ.update(WAYLAND_DISPLAY="cutefish-0", LUMINUX_CLIENT_GL="unverified",
                                  __EGL_VENDOR_LIBRARY_FILENAMES="/tmp/luminux-egl.json")
                route, env = windows.graphics()
                self.assertEqual(route, gpu)
                self.assertEqual(env["GALLIUM_DRIVER"], "zink")
                self.assertEqual(env["__EGL_VENDOR_LIBRARY_FILENAMES"], "/tmp/luminux-egl.json")
                self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
                with patch.object(Path, "is_file", return_value=False):
                    self.assertEqual(windows.graphics(), (gpu, None))

    def test_launch_argument_and_status(self):
        with patch.object(windows, "initialize"), patch.object(windows.subprocess, "Popen") as create:
            create.return_value.__enter__.return_value.wait.return_value = 37
            self.assertEqual(windows.run_exe(self.exe, {}, lambda: windows.report("running", "xclipse", "arm64")), 37)
            self.assertEqual(create.call_args.args[0], ["/usr/bin/wine", str(self.exe)])
            self.assertEqual(create.call_args.kwargs["cwd"], self.root)
            self.assertFalse(create.call_args.kwargs.get("shell"))
            self.assertEqual(windows.STATUS.read_text(), "running xclipse arm64\n")

    def test_replacement_during_prefix_setup(self):
        def replace(_):
            replacement = self.root / "other.exe"
            replacement.write_bytes(image())
            replacement.replace(self.exe)

        with patch.object(windows, "initialize", side_effect=replace), patch.object(windows.subprocess, "Popen") as proc:
            with self.assertRaises(windows.WindowsError):
                windows.run_exe(self.exe, {}, approved=self.exe.stat())
            proc.assert_not_called()

    def test_prefix_setup_and_retry(self):
        with patch.object(windows.os, "geteuid", return_value=1000), patch.object(windows.subprocess, "run") as run:
            run.return_value.returncode = 1
            with self.assertRaises(windows.WindowsError):
                windows.initialize({})
            self.assertFalse((windows.PREFIX / ".luminux-driver").exists())
            (windows.PREFIX / "user.reg").touch()
            run.reset_mock()
            run.return_value.returncode = 0
            windows.initialize({})
            self.assertEqual(run.call_count, 2)
            self.assertIn("wayland,x11", run.call_args.args[0])
            windows.initialize({})
            self.assertEqual(run.call_count, 2)
            windows.initialize({"LUMINUX_WINDOWS_X11": "1", "DISPLAY": ":1"})
            self.assertIn("x11,wayland", run.call_args.args[0])

    def test_first_launch_waits_for_registry_save(self):
        registry = windows.PREFIX / "user.reg"
        marker = windows.PREFIX / ".luminux-driver"

        def delayed(command, **kwargs):
            if command == ["/usr/bin/wineserver", "-w"]:
                self.assertFalse(marker.exists())
                registry.touch()
            return subprocess.CompletedProcess(command, 0)

        with patch.object(windows.os, "geteuid", return_value=1000), patch.object(windows.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0)
            with self.assertRaises(windows.WindowsError):
                windows.initialize({})
            self.assertFalse(marker.exists())
            run.side_effect = delayed
            windows.initialize({})
            self.assertTrue(marker.is_file())
            run.reset_mock()
            windows.initialize({})
            run.assert_not_called()

    def test_install_and_document_arguments_are_literal(self):
        source = self.root / "Work tools & notes.msi"
        data = bytearray(1024)
        data[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
        struct.pack_into("<HHHH", data, 26, 3, 0xfffe, 9, 6)
        source.write_bytes(data)
        devices = windows.PREFIX / "dosdevices"
        devices.mkdir(parents=True)
        (devices / "z:").symlink_to("/")
        winpath = "Z:" + str(source).replace("/", "\\")
        with patch.object(windows, "initialize"), patch.object(windows, "execute", return_value=0) as proc:
            windows.run_msi(source, {})
            self.assertEqual(proc.call_args.args[0], ["msiexec.exe", "/i", winpath, "REBOOT=ReallySuppress"])
            windows.run_msi(source, {}, quiet=True, uninstall=True)
            self.assertEqual(proc.call_args.args[0][1:4], ["/x", winpath, "/qn"])
            document = windows.PREFIX / "drive_c/Report $(touch other).txt"
            document.parent.mkdir()
            document.write_text("quarterly")
            proof = document.stat()
            windows.run_exe(self.exe, {}, document=(document, proof))
            self.assertEqual(proc.call_args.args[0], [str(self.exe), r"C:\Report $(touch other).txt"])
            document.write_text("changed report")
            with self.assertRaises(windows.WindowsError):
                windows.run_exe(self.exe, {}, document=(document, proof))
            self.assertEqual(proc.call_count, 3)

    def test_reject_fake_msi_and_alternate_drive(self):
        installer = self.root / "setup.msi"
        installer.write_bytes(image())
        with self.assertRaises(windows.WindowsError):
            windows.run_msi(installer, {})
        with self.assertRaises(windows.WindowsError):
            windows.windows_path(installer)
        with self.assertRaises(windows.WindowsError):
            windows.run_tool("cmd.exe", {})

    def test_program_library_excludes_links_and_uninstallers(self):
        folder = windows.PREFIX / "drive_c/Program Files (x86)/Accounting Suite"
        folder.mkdir(parents=True)
        editor = folder / "Editor.exe"
        editor.write_bytes(image())
        (folder / "unins000.exe").write_bytes(image())
        (folder / "foreign").symlink_to(self.root)
        (folder / "link.exe").symlink_to(self.exe)
        (folder / "unsafe.lnk").touch()
        self.assertEqual(windows.installed_programs(), [editor])

    def test_mono_refresh_keeps_an_existing_prefix(self):
        windows.PREFIX.mkdir()
        user = windows.PREFIX / "user.reg"
        user.write_text("existing")
        (windows.PREFIX / ".luminux-driver").write_text("wayland,x11")
        with patch.object(windows.os, "geteuid", return_value=1000), \
                patch.object(windows, "mono_ready", return_value=True), \
                patch.object(windows.subprocess, "run") as run:
            run.return_value.returncode = 0
            env = windows.graphics(True)[1]
            self.assertEqual(env["WINEDLLOVERRIDES"], "mshtml=")
            windows.initialize(env)
            self.assertEqual(run.call_args_list[0].args[0], [windows.WINEBOOT, "-u"])
            self.assertEqual(user.read_text(), "existing")
            run.reset_mock()
            windows.initialize(env)
            run.assert_not_called()

    def test_reject_root(self):
        with patch.object(windows.os, "geteuid", return_value=0):
            with self.assertRaises(windows.WindowsError):
                windows.initialize({})
            self.assertFalse(windows.PREFIX.exists())


if __name__ == "__main__":
    unittest.main()
