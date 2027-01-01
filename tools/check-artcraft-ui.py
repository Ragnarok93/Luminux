#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the Cutefish ArtCraft catalog, confirmations and launcher dispatch offline."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
STORE = runpy.run_path(str(ASSETS / "cutefish-store.py"))
ALIASES = {
    "photocraft": "photoshop", "vectorcraft": "illustrator", "filmcraft": "premiere pro",
    "lightcraft": "lightroom", "effectcraft": "after effects", "designcraft": "indesign",
    "pdfcraft": "acrobat", "anicraft": "animate", "texturecraft": "substance 3d painter",
    "materialcraft": "substance 3d designer",
}


class ArtCraftStore(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "catalog.json").write_text("[]")
        self.installed = set()
        self.requests = []
        self.signal = None
        self.enterContext(patch.dict(os.environ, HOME=str(root), LUMINUX_CATALOG_INSTALL="1"))
        self.enterContext(patch.dict(
            STORE["catalog"].__globals__, STORE=root, BIN=root, APPS=root / "applications", INDEX=root / "index",
            coding_manager=lambda: None, installed_packages=Mock(return_value=self.installed),
            installed_desktop_apps=Mock(return_value=[]), launcher_for=self.launcher,
            package_status=lambda: self.signal, send_request=self.requests.append))

    def launcher(self, slug):
        if slug in self.installed:
            return f"/usr/share/applications/ai.storyteller.{slug}.desktop"

    def test_entries_and_trust(self):
        apps = STORE["artcraft_catalog"]()
        self.assertEqual(set(apps), set(ALIASES))
        for slug, alias in ALIASES.items():
            with self.subTest(slug=slug):
                app = apps[slug]
                self.assertEqual((app.id, app.name.lower(), app.category), (slug, slug, "ArtCraft"))
                self.assertTrue(app.repo and app.version and app.size > 0)
                self.assertFalse(app.installed or app.bundled or app.tool)
                self.assertEqual(app.architecture, "arm64")
                self.assertIn("ArtCraft", app.source)
                self.assertTrue(app.matches(alias) and app.matches("artcraft"))
                self.assertEqual(Path(app.icon_path), ASSETS / "artcraft-icons" / (slug + ".png"))
                with self.assertRaises(STORE["StoreError"]):
                    STORE["launch_args"](app)
                STORE["request_install"](app)
                self.assertEqual(self.requests.pop(), "install-artcraft-" + slug)
        self.installed.add("photocraft")
        with patch.dict(os.environ, LUMINUX_CATALOG_INSTALL="0"):
            self.assertEqual(set(STORE["artcraft_catalog"]()), {"photocraft"})
            with self.assertRaises(STORE["StoreError"]):
                STORE["request_install"](apps["filmcraft"])
            self.assertEqual(self.requests, [])
            self.assertEqual(STORE["launch_args"](apps["photocraft"]),
                             ("/usr/bin/gio", ["launch", self.launcher("photocraft")]))

    def test_store_window(self):
        from PyQt6.QtGui import QIcon
        from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

        apps = STORE["catalog"]()

        def inspect(qt):
            window = next(w for w in qt.topLevelWidgets() if w.objectName() == "store")
            nav = {button.accessibleName(): button for button in window.group.buttons()}

            def actions():
                return {w.accessibleName(): w for w in window.scroll.findChildren(QPushButton)}

            def finish():
                deadline = time.monotonic() + 10
                while window.job and time.monotonic() < deadline:
                    qt.processEvents()
                    time.sleep(.01)
                self.assertIsNone(window.job)

            window.resize(644, 404)
            nav["ArtCraft"].click()
            qt.processEvents()
            self.assertEqual(window.heading.text(), "ArtCraft")
            rows = actions()
            self.assertEqual({k for k in rows if k.startswith("Install ")},
                             {"Install " + apps[key].name for key in ALIASES})
            for key in ALIASES:
                app = apps[key]
                source = QIcon(str(app.icon_path))
                self.assertFalse(source.pixmap(44, 44).isNull(), key)
                expected = STORE["render_app_icon"](source, app.name, key, 44).toImage()
                row = rows["Details for " + app.name]
                row.grab()  # Force lazy painting even outside the viewport.
                self.assertIn(expected, [w.pixmap().toImage() for w in row.findChildren(QLabel)
                                         if w.pixmap() and not w.pixmap().isNull()], key)

            window.resize(984, 556)
            window.search.setText("Photoshop")
            window.refresh()
            self.assertEqual(window.count.text(), "1 result")
            with patch.object(window, "approve_package", side_effect=[False, True]) as approve:
                actions()["Install PhotoCraft"].click()
                self.assertIsNone(window.job)
                self.assertEqual(self.requests, [])
                actions()["Install PhotoCraft"].click()
                finish()
                self.assertEqual(approve.call_count, 2)
            self.assertEqual(self.requests, ["install-artcraft-photocraft"])
            self.signal = STORE["PackageStatus"](1, self.requests[0], "artcraft-32", False)
            window.check_status()
            self.assertIn("32%", window.status.original)
            self.assertFalse(actions()["Install PhotoCraft"].isEnabled())
            self.installed.add("photocraft")
            self.signal = STORE["PackageStatus"](2, self.requests[0], "done", False)
            window.check_status()
            nav["Installed"].click()
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as launch:
                actions()["Open PhotoCraft"].click()
                finish()
                self.assertEqual(launch.call_args.args[0], ["/usr/bin/gio", "launch", self.launcher("photocraft")])
            self.assertIn("Starting PhotoCraft", window.status.original)

            def repair(dialog):
                button, = [item for item in dialog.findChildren(QPushButton)
                           if item.text() == "Install GTK dialogs for all ArtCraft apps"]
                button.click()

            with patch.object(QDialog, "exec", repair), patch.object(window, "request") as request:
                window.details(apps["photocraft"])
                package, action = request.call_args.args
                self.assertEqual((package.id, action), ("zenity", "install"))
            window.close()
            return 0

        with patch.object(QApplication, "exec", inspect):
            self.assertEqual(STORE["window"](apps), 0)


if __name__ == "__main__":
    unittest.main()
