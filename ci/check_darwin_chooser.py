#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Use real Qt controls. No downloaded application runs in this test."""
import importlib.util
import os
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QCheckBox, QComboBox, QMessageBox, QPlainTextEdit, QPushButton

assets = Path(__file__).resolve().parents[1] / "app/src/main/assets"
sys.path.insert(0, str(assets))
spec = importlib.util.spec_from_file_location("reef", assets / "cutefish-reef.py")
reef = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reef)
import darwin_setup


class Chooser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication([])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.darling = self.root / "darling"
        self.reef = self.root / "reef"
        self.reef.touch(mode=0o700)
        self.bundle = self.root / "ARM test.app"
        binary = self.bundle / "Contents/MacOS/Demo"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 0, 0, 0, 0))
        (self.bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Demo"}))
        for each in (patch.object(reef, "REEF", self.reef), patch.object(reef, "APPS", self.root),
                     patch.object(reef.darwin_runtime, "DARLING", self.darling),
                     patch.dict(os.environ, {"LUMINUX_CATALOG_INSTALL": "1"})):
            each.start()
            self.addCleanup(each.stop)

    def choose(self, action):
        errors = []
        def drive():
            dialog = self.qt.activeModalWidget()
            try:
                combo = dialog.findChild(QComboBox)
                buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
                action(dialog, combo, buttons)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()
        QTimer.singleShot(0, drive)
        result = reef.chooser()
        if errors:
            raise errors[0]
        return result

    def test_standard_proot_keeps_reef_without_starting_a_download(self):
        def drive(dialog, combo, buttons):
            buttons["Set up Darling…"].click()
            self.assertEqual(combo.currentData(), "reef")
            dialog.reject()
        with patch.dict(os.environ, {"LUMINUX_DARLING_PROOT": "0"}), patch.object(darwin_setup, "setup") as setup:
            self.assertIsNone(self.choose(drive)[0])
            setup.assert_not_called()

    def test_setup_preserves_reef_and_requires_explicit_choice(self):
        def drive(dialog, combo, buttons):
            self.assertEqual(combo.currentData(), "reef")
            buttons["Set up Darling…"].click()
            self.assertEqual(combo.currentData(), "reef")
            self.assertEqual(buttons["Set up Darling…"].text(), "Test Darling")
            combo.setCurrentIndex(combo.findData("darling"))
            self.assertFalse(dialog.findChild(QCheckBox).isVisible())
            buttons["Open"].click()
        def installed(parent):
            self.darling.touch()
            return True
        with patch.object(darwin_setup, "setup", installed):
            self.assertEqual(self.choose(drive)[::2], (self.bundle, "darling"))

    def test_test_button_does_not_open_the_selected_mac_app(self):
        self.darling.touch()
        def drive(dialog, combo, buttons):
            buttons["Test Darling"].click()
            self.assertEqual(combo.currentData(), "reef")
            dialog.reject()
        with patch.object(reef.darwin_runtime, "device_test", return_value="Test passed") as test, \
             patch.object(QMessageBox, "information") as result, patch.object(reef, "report") as report:
            self.assertIsNone(self.choose(drive)[0])
            test.assert_called_once_with()
            result.assert_called_once()
            report.assert_called_once_with("darling-tested")

    def test_inspect_without_reef_or_darling(self):
        self.reef.unlink()
        def drive(dialog, combo, buttons):
            self.assertFalse(buttons["Open"].isEnabled())
            self.assertTrue(buttons["Frameworks"].isEnabled())
            result = []
            def read():
                details = self.qt.activeModalWidget()
                message = details.findChild(QPlainTextEdit).toPlainText()
                if message.startswith("Reading") and len(result) < 100:
                    result.append("")
                    QTimer.singleShot(50, read)
                    return
                result.append(message)
                details.reject()
            QTimer.singleShot(50, read)
            buttons["Frameworks"].click()
            self.assertIn("Direct framework links", result[-1])
            dialog.reject()
        self.assertIsNone(self.choose(drive)[0])


if __name__ == "__main__":
    unittest.main()
