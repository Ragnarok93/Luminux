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
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox, QPushButton
except ImportError:
    QApplication = None

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
STORE = runpy.run_path(str(ASSETS / "cutefish-store.py"))
NAMES = {"chatgpt": "ChatGPT", "claude-desktop": "Claude Desktop", "antigravity": "Antigravity",
         "freebuff-desktop": "Freebuff Desktop",
         "deepseek": "DeepSeek", "gemini": "Gemini", "grok": "Grok", "perplexity": "Perplexity",
         "t3": "T3 Code", "t3-web": "T3 Code Web", "codex": "OpenAI Codex",
         "opencode-desktop": "OpenCode Desktop", "agy": "Antigravity CLI",
         "claude": "Claude Code", "opencode": "OpenCode", "freebuff": "Freebuff"}
WEB_APPS = ("deepseek", "gemini", "grok", "perplexity")
CHATS = ("chatgpt", "claude-desktop", "antigravity", "freebuff-desktop", *WEB_APPS)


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
if action in ("shortcut", "unshortcut"):
    receipt = root / (ids[0]+".shortcut")
    if action == "shortcut":
        receipt.touch()
    else:
        receipt.unlink()
    sys.exit(0)
if ids in (["deepseek"], ["freebuff-desktop"]):
    receipt = root / ids[0]
    if action == "install":
        receipt.touch()
    if action == "remove":
        receipt.unlink()
    sys.exit(0)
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
        self.installed = set()
        manager = STORE["coding_manager"]()
        self.enterContext(patch.object(manager, "available_tool", lambda key: bool(self.status(key)["version"])))
        self.tools = SimpleNamespace(status=self.status, TOOLS=NAMES, is_proot=lambda: self.proot,
                                     preferred=manager.preferred, AGENTS=manager.AGENTS, icon_path=manager.icon_path,
                                     desktop_key=manager.desktop_key,
                                     browser_ready=lambda: False, WEB_APPS=manager.WEB_APPS, CHAT_URLS=manager.CHAT_URLS,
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
        installed = key in self.installed or (self.root / key).is_file()
        shortcut = key in CHATS and ((self.root / (key + ".shortcut")).is_file() or key in self.installed)
        if key in WEB_APPS:
            return dict(version="web" if shortcut else "", latest="", size=0, automatic=False, busy=False,
                        shortcut=shortcut)
        installed = installed or key == "codex" and (self.root / "installed").is_file()
        busy = installed and (self.root / "busy").is_file()
        return dict(version="1.0" if installed else "", latest="1.1" if (self.root / "checked").is_file() else "",
                    size=5242880, automatic=not (self.root / "manual").is_file(), busy=busy,
                    progress="Updating in background" if busy else "", shortcut=shortcut)

    def test_catalog_and_dispatch(self):
        with patch.dict(self.api, CODING_MANAGER=ASSETS / "coding_tools.py"):
            self.assertEqual(list(STORE["coding_manager"]().TOOLS.items()), list(NAMES.items()))
        self.assertEqual(set(self.tools.WEB_APPS), set(WEB_APPS))
        self.assertEqual(set(self.tools.CHAT_URLS), set(CHATS))
        self.assertEqual(set(NAMES), set(STORE["CODING"]))
        entries = STORE["coding_catalog"]()
        self.assertEqual(len(entries), len(NAMES))
        for key, app in entries.items():
            self.assertEqual(app.category, "AI")
            self.assertEqual(app.architecture, "web" if app.tool.key in CHATS else "arm64")
            self.assertEqual(app.tool.web, app.tool.key in WEB_APPS)
            self.assertEqual(app.tool.chat, app.tool.key in CHATS)
            self.assertTrue(app.matches("ai"))
            self.assertEqual(Path(app.icon_path).suffix, ".png")
            self.assertTrue(Path(app.icon_path).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertFalse(app.repo or app.bundled or app.installed or STORE["SAFE_PACKAGE"].fullmatch(key))
            for action in ("install", "remove", "open"):
                with self.assertRaises(STORE["StoreError"]):
                    STORE["perform"](app, action)
        (self.root / "installed").touch()
        (self.root / "checked").touch()
        app = STORE["coding_catalog"]()["coding:codex"]
        self.assertEqual(STORE["tool_version"](app), "Installed 1.0 → 1.1")
        self.assertEqual(STORE["launch_args"](app), ("/usr/bin/python3", [str(self.manager), "open", "codex"]))

    def test_companions_do_not_implicitly_install_the_cli(self):
        self.installed.update(("antigravity", "claude-desktop", "freebuff-desktop", "opencode-desktop", "t3"))
        apps = STORE["coding_catalog"]()
        self.assertFalse(any(apps["coding:" + key].matches("coding") for key in (*WEB_APPS, "chatgpt")))
        self.assertTrue(apps["coding:codex"].matches("coding:codex"))
        self.assertTrue(apps["coding:t3"].matches("coding"))
        self.assertEqual([a.tool.key for a in apps.values() if a.matches("chatgpt")], ["chatgpt", "codex"])
        self.assertEqual([a.tool.key for a in apps.values() if a.matches("freebuff")], ["freebuff-desktop", "freebuff"])
        self.assertTrue(apps["coding:freebuff-desktop"].matches("coding"))
        self.assertEqual(Path(apps["coding:freebuff-desktop"].icon_path).name, "freebuff.png")
        self.assertEqual([a.tool.key for a in apps.values() if a.tool.desktop], list(NAMES)[:-4])
        self.assertEqual({a.tool.key for a in apps.values() if a.tool.terminal}, set(self.tools.AGENTS))
        for key in ("agy", "claude", "opencode", "freebuff"):
            app = apps["coding:" + key]
            self.assertFalse(app.installed or app.tool.opens)
            self.assertTrue(app.matches("cli"))
            with self.assertRaises(STORE["StoreError"]):
                STORE["launch_args"](app)
        self.installed.update(self.tools.AGENTS)
        apps = STORE["coding_catalog"]()
        for cli, target in (("agy", "T3 Code"), ("claude", "T3 Code"), ("opencode", "OpenCode Desktop"),
                            ("freebuff", "")):
            self.assertEqual(apps["coding:" + cli].tool.opens, target)
        self.installed.remove("freebuff-desktop")
        apps = STORE["coding_catalog"]()
        self.assertTrue(apps["coding:freebuff"].installed)
        self.assertFalse(apps["coding:freebuff"].tool.opens)

    def test_legacy_store(self):
        with patch.dict(self.api, coding_manager=lambda: None):
            self.assertEqual(STORE["coding_catalog"](), {})

    @unittest.skipUnless(QApplication, "Install python3-pyqt6 for offscreen interactions")
    def test_shell_tiles_follow_installed_launchers(self):
        qt = QApplication([])
        cache = self.root / "icons"
        manager = STORE["coding_manager"]()
        with patch.object(manager, "APPS", self.root), patch.dict(self.api, installed_desktop_apps=lambda: []):
            self.tools.launcher = manager.launcher
            self.tools.launcher_text = manager.launcher_text
            STORE["sync_icons"](cache)
            fallback = self.root / "luminux-web"
            self.assertEqual({p.stem for p in fallback.glob("*.png")}, {*CHATS, "t3"})
            self.assertFalse(list(cache.glob("*.png")))
            self.assertFalse(list(self.root.glob("*.desktop")))
            self.installed.update(NAMES)
            for key in NAMES:
                manager.launcher(key).write_text(manager.launcher_text(key))
            STORE["sync_icons"](cache)
            tiles = {p.name[65:-4]: p for p in cache.glob("*.png")}
            self.assertEqual(set(tiles), {"luminux-coding-" + manager.desktop_key(key) for key in NAMES})
            for app in STORE["coding_catalog"]().values():
                expected = self.root / "expected.png"
                self.assertTrue(STORE["app_icon"](app, 128).save(str(expected), "PNG"))
                tile = tiles[manager.launcher(app.tool.key).stem]
                self.assertEqual(tile.read_bytes(), expected.read_bytes(), app.name)
                if app.tool.chat or app.tool.key == "t3":
                    self.assertEqual((fallback / (app.tool.key + ".png")).read_bytes(), tile.read_bytes())

            custom = manager.launcher("codex")
            custom.write_text("[Desktop Entry]\nIcon=my-icon\n")
            self.installed.remove("freebuff-desktop")
            STORE["sync_icons"](cache)
            self.assertFalse(tiles["luminux-coding-codex"].exists())
            self.assertFalse(tiles["luminux-coding-freebuff-desktop"].exists())
            self.assertTrue(tiles["luminux-coding-freebuff"].exists())
            self.assertEqual(custom.read_text(), "[Desktop Entry]\nIcon=my-icon\n")

    def check_local_package_approval(self, qt, window):
        from PyQt6.QtCore import Qt, QTimer

        for key, name in ((Qt.Key.Key_Escape, "auto-on"), (Qt.Key.Key_Y, "auto-off")):
            seen = []

            def activate():
                modal = qt.activeModalWidget()
                seen.append((isinstance(modal, QMessageBox), modal.parent() is window,
                             list(self.requests)))
                # Exercise the same shortcut as the real Wayland test.
                from PyQt6.QtCore import QEvent
                from PyQt6.QtGui import QKeyEvent
                for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                    qt.sendEvent(modal, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))

            QTimer.singleShot(60, activate)
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: qt.activeModalWidget().reject())
            timer.start(2000)
            window.manage(name)
            timer.stop()
            self.assertEqual(seen, [(True, True, [])])
        self.assertEqual(self.requests, ["auto-off"])
        self.requests.clear()
        window.awaiting = 0

    @unittest.skipUnless(QApplication, "Install python3-pyqt6 for offscreen interactions")
    def test_window(self):
        apps = STORE["coding_catalog"]()
        browser = STORE["App"]("firefox-esr", "Firefox ESR", "Web browser", "firefox-esr", "Internet",
                               bundled=False, repo=True, architecture="arm64")
        apps[browser.id] = browser

        real_exec = QMessageBox.exec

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
            self.assertEqual(window.search.text(), browser.id)
            with patch.object(window, "approve_package", return_value=False) as approve:
                qt.processEvents()
                approve.assert_called_once()
                self.assertIn("firefox-esr", approve.call_args.args[1])
                window.search.clear()
                window.select("AI")
                qt.processEvents()
                next(w for w in window.scroll.findChildren(QPushButton) if w.text() == "Install Firefox ESR").click()
                self.assertEqual(approve.call_count, 2)
            self.assertFalse(window.job)
            self.assertEqual(self.requests, [])
            apps.pop(browser.id)
            window.refresh()
            with patch.object(QMessageBox, "exec", lambda box: real_exec(box)):
                self.check_local_package_approval(qt, window)
            window.resize(644, 404)
            nav = {w.accessibleName(): w for w in window.group.buttons()}
            self.assertNotIn("Coding", nav)
            nav["AI"].click()
            qt.processEvents()
            self.assertEqual(window.heading.text(), "AI")
            self.assertEqual(window.count.text(), "15 results")
            self.assertIn("Firefox windows", " ".join(w.text() for w in window.scroll.findChildren(QLabel)))
            headings = [w.text() for w in window.scroll.findChildren(QLabel) if w.objectName() == "groupHeading"]
            self.assertEqual(headings[-3:], ["Web apps", "Coding workspaces", "Terminal tools"])
            buttons = [w.accessibleName() for w in window.scroll.findChildren(QPushButton)
                       if w.accessibleName().startswith("Install ")]
            self.assertEqual(buttons, ["Install " + name for key, name in NAMES.items()
                                       if key not in CHATS and key != "t3-web"])
            # Compare the actual row images with the packaged logos, including
            # duplicate editions. A readable PNG alone could still show a hammer.
            details = {w.accessibleName(): w for w in window.scroll.findChildren(QPushButton)}
            for key, name in NAMES.items():
                if key == "t3-web":
                    continue
                app = apps["coding:" + key]
                source = QIcon(app.icon_path)
                self.assertFalse(source.pixmap(44, 44).isNull(), name)
                icon = STORE["render_app_icon"](source, name, app.id, 44).toImage()
                self.assertLess(icon.pixelColor(0, 0).alpha(), 32)
                row = details["Details for " + name]
                row.grab()  # Paint even the rows outside the scroll area.
                images = [w.pixmap().toImage() for w in row.findChildren(QLabel)
                          if w.pixmap() and not w.pixmap().isNull()]
                self.assertIn(icon, images, name)
            def fallback(name):
                return STORE["render_app_icon"](QIcon(), name, name.lower(), 44).toImage()
            self.assertNotEqual(fallback("Example"), fallback("Sample"))
            self.assertEqual(fallback("Example"), fallback("Example"))
            self.assertLess(fallback("Example").pixelColor(0, 0).alpha(), 32)
            self.assertEqual(fallback("Example").pixelColor(22, 22).alpha(), 255)
            self.assertEqual([name for name in details if name.startswith("Add shortcut ")],
                             ["Add shortcut " + NAMES[key] for key in CHATS])
            self.assertEqual([name for name in details if name.startswith("Open ")],
                             ["Open " + NAMES[key] for key in CHATS])
            self.assertFalse(any(name.startswith("Web ") for name in details))
            self.missing = True
            for target in ("Open ChatGPT", "Open Freebuff Desktop", "Open DeepSeek", "Add shortcut DeepSeek",
                           "Open DeepSeek", "Add shortcut Freebuff Desktop"):
                click(target)
                wait(lambda: not window.tool_job)
            self.assertTrue(apps["coding:freebuff-desktop"].installed)
            self.assertFalse(apps["coding:freebuff-desktop"].has_package)
            self.assertEqual(apps["coding:deepseek"].version, "web")
            self.assertFalse(question.called)
            self.assertEqual(self.requests, [])
            self.assertNotIn("Automatic updates for DeepSeek",
                             [w.accessibleName() for w in window.scroll.findChildren(QCheckBox)])
            click("Remove shortcut DeepSeek")
            wait(lambda: not window.tool_job)
            self.assertFalse(apps["coding:deepseek"].installed)
            self.missing = False
            self.installed.update(("claude", "freebuff", "t3-web"))
            window.refresh_tools()
            self.assertEqual(apps["coding:claude"].tool.opens, "T3 Code")
            self.installed.add("claude-desktop")
            window.refresh_tools()
            self.assertEqual(apps["coding:claude"].tool.opens, "T3 Code")
            actions = {w.accessibleName(): w for w in window.scroll.findChildren(QPushButton)}
            self.assertIn("T3 Code", actions["Open Claude Code"].toolTip())
            self.assertIn("Open Claude Desktop", actions)
            self.assertNotIn("Terminal Claude Desktop", actions)
            self.assertNotIn("Open Freebuff", actions)
            self.assertNotIn("Open T3 Code Web", actions)
            for target in ("Open T3 Code", "Open Claude Code", "Terminal Claude Code", "Terminal Freebuff"):
                click(target)
                wait(lambda: not window.tool_job)
            from PyQt6.QtWidgets import QDialog
            def package_action(title):
                def inspect_details(dialog):
                    controls = {w.text(): w for w in dialog.findChildren(QPushButton)}
                    self.assertIn(title, controls)
                    controls[title].click()
                    return 1
                with patch.object(QDialog, "exec", inspect_details):
                    window.details(apps["coding:freebuff-desktop"])
                wait(lambda: not window.tools_busy())
            question.return_value = QMessageBox.StandardButton.Yes
            package_action("Install desktop package")
            self.assertIn("ARM64 desktop package", question.call_args.args[2])
            self.assertTrue(apps["coding:freebuff-desktop"].has_package)
            self.assertFalse(apps["coding:freebuff"].tool.opens)
            click("Open Freebuff Desktop")
            wait(lambda: not window.tool_job)
            package_action("Open desktop package")
            package_action("Remove package")
            self.assertTrue(apps["coding:freebuff-desktop"].installed)
            click("Remove shortcut Freebuff Desktop")
            wait(lambda: not window.tool_job)
            self.assertFalse(apps["coding:freebuff-desktop"].installed)
            self.assertTrue(apps["coding:freebuff"].installed)
            question.return_value = QMessageBox.StandardButton.No
            self.installed.clear()
            window.refresh_tools()
            self.proot = True
            window.refresh()
            window.search.setText("chatgpt")
            window.refresh()
            self.assertEqual(window.count.text(), "2 results")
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
            self.assertIn("also install Git, ripgrep, Bubblewrap", question.call_args.args[2])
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
            click("Terminal OpenAI Codex")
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
                ["web chatgpt", "web freebuff-desktop", "web deepseek", "shortcut deepseek", "web deepseek",
                 "shortcut freebuff-desktop", "unshortcut deepseek", "open t3-web", "open claude", "console claude",
                 "console freebuff", "check freebuff-desktop", "install freebuff-desktop", "web freebuff-desktop",
                 "native freebuff-desktop", "remove freebuff-desktop", "unshortcut freebuff-desktop",
                 "check codex", "check codex",
                 "install codex", "check codex", "install codex", "install codex", "open codex",
                 "console codex", "auto-off codex", "update codex", "remove codex"])
            window.close()
            return 0

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question, \
             patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Retry) as retry, \
             patch.dict(self.api, installed_packages=Mock(return_value=set()), repository=lambda query: []), \
             patch.object(QApplication, "exec", inspect):
            self.assertEqual(STORE["window"](apps, firefox=True), 0)


if __name__ == "__main__":
    unittest.main()
