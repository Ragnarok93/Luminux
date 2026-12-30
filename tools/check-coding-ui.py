#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the Store's local catalog and PyQt actions without network or real package installs."""
import os
from pathlib import Path
import runpy
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox, QPushButton
except ImportError:
    QApplication = None

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
STORE = runpy.run_path(str(ASSETS / "cutefish-store.py"))
NAMES = {"t3": "T3 Code", "t3-web": "T3 Code Web", "claude": "Claude Code",
         "codex": "OpenAI Codex", "freebuff": "Freebuff", "opencode": "OpenCode"}


class CodingStore(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.manager = self.root / "coding_tools.py"
        self.manager.write_text("""
from pathlib import Path
import sys, time
root = Path(__file__).parent
action, *ids = sys.argv[1:]
with (root / "calls").open("a") as f:
    print(action, *ids, file=f)
if action == "check":
    (root / "checked").touch()
if action == "install":
    print("Downloading 4.0 / 5.0 MiB (80%)", flush=True)
    if (root / "pause").exists():
        time.sleep(15)
    if (root / "fail").exists():
        (root / "fail").unlink()
        print("Download interrupted. Retry.")
        sys.exit(1)
    (root / "installed").touch()
if action == "auto-off":
    (root / "manual").touch()
if action == "remove":
    (root / "installed").unlink()
""")
        self.proot = False
        self.missing = False
        self.tools = SimpleNamespace(status=self.status, TOOLS=NAMES, is_proot=lambda: self.proot,
                                     needs_dependencies=lambda: self.missing)
        self.signal = None
        self.requests = []
        self.api = STORE["coding_catalog"].__globals__
        self.enterContext(patch.dict(self.api, coding_manager=lambda: self.tools, CODING_MANAGER=self.manager,
                                     catalog=STORE["coding_catalog"], send_request=self.requests.append,
                                     package_status=lambda: self.signal, update_plan=lambda: ([], 0),
                                     INDEX=self.root / "index"))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), LUMINUX_CATALOG_INSTALL="1"))

    def status(self, key):
        installed = key == "codex" and (self.root / "installed").is_file()
        busy = installed and (self.root / "busy").is_file()
        return dict(version="1.0" if installed else "", latest="1.1" if (self.root / "checked").is_file() else "",
                    size=5242880, automatic=not (self.root / "manual").is_file(), busy=busy,
                    progress="Updating in background" if busy else "")

    def test_catalog_and_dispatch(self):
        with patch.dict(self.api, CODING_MANAGER=ASSETS / "coding_tools.py"):
            self.assertEqual(STORE["coding_manager"]().TOOLS, NAMES)
        self.assertEqual(set(NAMES), set(STORE["CODING"]))
        entries = STORE["coding_catalog"]()
        self.assertEqual(len(entries), len(NAMES))
        for key, app in entries.items():
            self.assertTrue(app.category == "Coding" and app.architecture == "arm64")
            self.assertTrue(app.matches("ai coding"))
            self.assertFalse(app.repo or app.bundled or app.installed or STORE["SAFE_PACKAGE"].fullmatch(key))
            for action in ("install", "remove", "open"):
                with self.assertRaises(STORE["StoreError"]):
                    STORE["perform"](app, action)
        (self.root / "installed").touch()
        (self.root / "checked").touch()
        app = STORE["coding_catalog"]()["coding:codex"]
        self.assertEqual(STORE["tool_version"](app), "Installed 1.0 → 1.1")
        self.assertEqual(STORE["launch_args"](app), ("/usr/bin/python3", [str(self.manager), "open", "codex"]))

    def test_legacy_store(self):
        with patch.dict(self.api, coding_manager=lambda: None):
            self.assertEqual(STORE["coding_catalog"](), {})

    @unittest.skipUnless(QApplication, "Install python3-pyqt6 for offscreen interactions")
    def test_window(self):
        apps = STORE["coding_catalog"]()

        def inspect(qt):
            def wait(condition):
                deadline = time.monotonic() + 5
                while not condition() and time.monotonic() < deadline:
                    qt.processEvents()
                    time.sleep(0.01)
                self.assertTrue(condition())

            def click(name, kind=QPushButton):
                control = next(w for w in window.scroll.findChildren(kind) if w.accessibleName() == name)
                self.assertTrue(control.isEnabled())
                control.click()

            window = next(w for w in qt.topLevelWidgets() if w.objectName() == "store")
            window.resize(644, 404)
            window.select("Coding")
            qt.processEvents()
            self.assertIn("Native chroot", " ".join(w.text() for w in window.scroll.findChildren(QLabel)))
            self.proot = True
            window.refresh()
            self.assertIn("PRoot", " ".join(w.text() for w in window.scroll.findChildren(QLabel)))
            window.search.setText("chatgpt")
            window.refresh()
            self.assertIn("1 result", window.count.text())
            click("Install OpenAI Codex")
            wait(lambda: not window.tool_job)
            self.assertFalse((self.root / "installed").is_file())
            self.assertIn("5.0 MiB", question.call_args.args[2])
            question.return_value = QMessageBox.StandardButton.Yes
            (self.root / "pause").touch()
            click("Install OpenAI Codex")
            wait(lambda: window.meter.value() == 80)
            window.cancel.click()
            wait(lambda: not window.tool_job)
            self.assertFalse((self.root / "installed").is_file())
            (self.root / "pause").unlink()
            deps = STORE["CODING_DEPS"]
            self.missing = True
            for seq, action, phase in [(1, deps, "cancelled"), (2, deps, "failed"), (3, "check", "done")]:
                window.confirm_tool(apps["coding:codex"], "install")
                self.assertEqual(self.requests[-1], deps)
                self.signal = STORE["PackageStatus"](seq, action, phase, False)
                window.check_status()
                self.assertFalse(window.tools_busy())
            window.confirm_tool(apps["coding:codex"], "install")
            window.awaiting = time.monotonic() - 1
            window.check_status()
            self.signal = STORE["PackageStatus"](4, deps, "done", False)
            window.check_status()
            self.assertFalse(window.tools_busy())
            (self.root / "fail").touch()
            click("Install OpenAI Codex")
            wait(lambda: not window.tool_job)
            self.assertTrue(window.pending_tool)
            self.assertIn("Confirm the Debian dependencies", question.call_args.args[2])
            self.signal = STORE["PackageStatus"](5, deps, "confirm", False)
            window.check_status()
            self.assertTrue(window.pending_tool)
            self.missing = False
            self.signal = STORE["PackageStatus"](6, deps, "done", False)
            window.check_status()
            wait(lambda: not window.tools_busy())
            self.assertEqual(retry.call_count, 1)
            window.select("Offline")
            self.assertEqual(window.count.text(), "0 results")
            window.select("Installed")
            (self.root / "busy").touch()
            window.refresh_tools()
            self.assertIn("Updating in background", [w.text() for w in window.scroll.findChildren(QLabel)])
            self.assertFalse(next(w for w in window.scroll.findChildren(QCheckBox)
                                  if w.accessibleName() == "Automatic updates for OpenAI Codex").isEnabled())
            (self.root / "busy").unlink()
            window.refresh_tools()
            click("Open OpenAI Codex")
            wait(lambda: not window.tool_job)
            window.select("Updates")
            wait(lambda: not window.scan)
            click("Automatic updates for OpenAI Codex", QCheckBox)
            wait(lambda: not window.tool_job)
            self.assertFalse(apps["coding:codex"].tool.automatic)
            click("Update OpenAI Codex")
            wait(lambda: not window.tool_job)
            click("Remove OpenAI Codex")
            wait(lambda: not window.tool_job)
            self.assertFalse(apps["coding:codex"].installed)
            self.assertEqual((self.root / "calls").read_text().splitlines(),
                ["check codex", "check codex", "install codex", "check codex", "install codex", "install codex",
                 "open codex", "auto-off codex", "update codex", "remove codex"])
            window.close()
            return 0

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question, \
             patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Retry) as retry, \
             patch.object(QApplication, "exec", inspect):
            self.assertEqual(STORE["window"](apps), 0)


if __name__ == "__main__":
    unittest.main()
