#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the Cutefish setup dialog without a desktop, downloads or an installed runtime."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
import darwin_setup as ui

spec = importlib.util.spec_from_file_location("store", Path(ui.__file__).with_name("cutefish-store.py"))
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)


class DarwinSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.files = self.tmp / "luminux-darling"
        self.request = self.tmp / "luminux-store-darling.request"
        self.cancel = self.tmp / ui.CANCEL
        self.installer = self.tmp / "darwin_install.py"
        for change in (patch.object(ui, "TMP", self.tmp), patch.dict(os.environ, {"LUMINUX_CATALOG_INSTALL": "1"})):
            change.start()
            self.addCleanup(change.stop)

    def start(self):
        dialog = ui.SetupDialog(None)
        self.addCleanup(dialog.deleteLater)
        dialog.begin()
        return dialog

    def publish(self, text):
        (self.tmp / "luminux-store.status").write_text(text + "\n")

    def download(self):
        self.files.mkdir()
        for name in ui.ARCHIVES:
            (self.files / name).write_bytes(b"fixture")

    def test_store_observes_darling_without_enabling_download_requests(self):
        with patch.object(store, "read_file") as read:
            for phase in ("confirm", "refresh", "download0", "download42", "download100"):
                read.return_value = f"1 darling {phase} on\n".encode()
                state = store.package_status()
                self.assertTrue(state.automatic)
                self.assertIn(state.phase, store.ACTIVE_PHASES)
                self.assertIn("Darling", store.operation_message(state))
            for phase in ("done", *ui.FAILURES):
                read.return_value = f"2 darling {phase} off\n".encode()
                state = store.package_status()
                self.assertFalse(state.automatic)
                self.assertIn(state.phase, store.RESULT_PHASES)
                self.assertIn("Darling", store.operation_message(state))
            read.return_value = b"3 darling done on\n"
            self.assertEqual(store.package_status(), store.PackageStatus(3, "darling", "done", True))
            for invalid in ("darling download101", "darling install", "update download50"):
                read.return_value = f"3 {invalid} on\n".encode()
                self.assertIsNone(store.package_status())
        with patch.dict(os.environ, {"LUMINUX_CATALOG_INSTALL": "1"}), \
             patch.object(store.os, "open") as create, self.assertRaises(store.StoreError):
            store.send_request("darling")
        create.assert_not_called()

    def test_confirm_progress_and_install(self):
        self.publish("4 darling done on")
        dialog = self.start()
        self.assertEqual(self.request.read_bytes(), b"")
        for text in ("4 darling done on", "5 update done off", "6 darling download101 on"):
            self.publish(text)
            dialog.poll()
            self.assertTrue(dialog.waiting)
            self.assertEqual(dialog.bar.maximum(), 0)
        self.publish("7 darling confirm off")
        dialog.poll()
        self.assertIn("Preparing", dialog.message.text())
        self.publish("8 darling download37 on")
        dialog.poll()
        self.assertEqual(dialog.bar.value(), 37)
        self.download()
        self.install_fixture()
        self.publish("9 darling done on")
        dialog.poll()
        dialog.reject()  # Escape must not interrupt extraction.
        self.assertFalse(dialog.button.isEnabled())
        self.assertFalse(self.cancel.exists())
        self.assertTrue(dialog.install.waitForFinished(10000))
        self.assertEqual(dialog.bar.value(), 72)
        self.assertTrue(dialog.success)
        self.assertIn("Test Darling", dialog.message.text())
        self.assertFalse(self.files.exists())
        dialog.button.click()
        self.assertEqual(dialog.result(), 1)

    def install_fixture(self):
        self.installer.write_text("print('Installing Darling… 72%')\n")

    def test_cancel_timeout_and_retry(self):
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        self.assertFalse(ui.setup(None))
        self.assertFalse(self.request.exists())
        self.assertFalse(self.cancel.exists())
        with patch.object(ui.QMessageBox, "question", return_value=ui.QMessageBox.StandardButton.Yes):
            QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
            self.assertFalse(ui.setup(None))
        self.assertEqual(self.cancel.read_bytes(), b"")
        dialog = self.start()
        self.assertFalse(self.cancel.exists())
        dialog.deadline = 0
        dialog.poll()
        self.assertFalse(dialog.timer.isActive())
        self.assertTrue(self.cancel.exists())
        self.assertIn("No response", dialog.message.text())

    def test_errors_keep_archives_for_retry(self):
        self.download()
        for message in ("Free at least 5 GiB in Home.", "Traceback: /private/path\nline 2"):
            self.installer.write_text(f"import sys\nsys.exit({message!r})\n")
            dialog = self.start()
            self.assertTrue(dialog.install.waitForFinished(10000))
            self.assertFalse(dialog.success)
            self.assertTrue(dialog.button.isEnabled())
            self.assertNotIn("/private", dialog.message.text())
            if "5 GiB" in message:
                self.assertEqual(dialog.message.text(), message)
            self.assertIsNotNone(ui.archives())
        self.install_fixture()
        dialog = self.start()
        self.assertTrue(dialog.install.waitForFinished(10000))
        self.assertTrue(dialog.success)
        self.assertFalse(self.request.exists())

    def test_terminal_status_and_catalog(self):
        for i, phase in enumerate((*ui.FAILURES, "done"), start=1):
            dialog = self.start()
            self.publish(f"{i} darling {phase} off")
            dialog.poll()
            self.assertFalse(dialog.success)
            self.assertFalse(dialog.waiting)
            self.assertTrue(dialog.button.isEnabled())
        self.request.unlink()
        with patch.dict(os.environ, {"LUMINUX_CATALOG_INSTALL": "0"}):
            self.assertFalse(self.start().waiting)
        with patch.object(ui.os, "geteuid", return_value=0):
            self.assertFalse(self.start().waiting)
        self.assertFalse(self.request.exists())

    def test_links_and_replacements(self):
        self.download()
        snapshot = ui.archives()
        self.files.rename(self.tmp / "outside")
        self.files.symlink_to(self.tmp / "outside")
        self.assertIsNone(ui.archives(remove=snapshot))
        self.assertTrue((self.files / ui.ARCHIVES[0]).is_file())
        self.request.symlink_to(self.installer)
        self.assertFalse(self.start().waiting)
        self.assertFalse(self.installer.exists())


if __name__ == "__main__":
    unittest.main()
