#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Store policy checks. --store-ui also uses the installed Debian ARM64 editors."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
STORE = runpy.run_path(str(ASSETS / "cutefish-store.py"))
HELPER = ASSETS / "menu_integration.py"


class StorePolicy(unittest.TestCase):
    def test_display_and_privilege_boundary(self):
        session = STORE["menu_session"]
        with patch.dict(session.__globals__, MENU_HELPER=Path(__file__)), patch.dict(os.environ):
            for socket in ("", "wayland-0", "cutefish-0"):
                os.environ["WAYLAND_DISPLAY"] = socket
                for uid in (0, 1000):
                    with patch.object(os, "geteuid", return_value=uid):
                        self.assertEqual(session(), uid != 0 and socket == "cutefish-0")

    def test_lookup_uses_exact_desktop_id(self):
        desktop = STORE["menu_desktop_id"]
        self.assertEqual(desktop(STORE["BUILTINS"][0]), "cutefish-settings.desktop")
        self.assertEqual(desktop(STORE["App"]("qps", "Qps", "", "", bundled=False)), "luminux-store-qps.desktop")
        profile = dict(name="Editor", package="example", id="second.desktop", status="Partially integrated",
                       reason="The app keeps its menu.", toolkit="GTK 3", enabled=False)
        other = dict(profile, id="first.desktop", enabled=True, status="Native")
        for automatic in (True, False):
            data = json.dumps(dict(automatic=automatic, apps=[other, profile]))
            text, checked = STORE["menu_details"](data, "second.desktop")
            self.assertFalse(checked)
            self.assertIn(profile["status"], text)
            self.assertIn(profile["reason"], text)
            self.assertIn("Off for this app" if automatic else "Automatic integration is off", text)
            self.assertNotIn("Native", text)
            self.assertIsNone(STORE["menu_details"](data, "missing.desktop")[1])
        for apps in ([profile, profile], [dict(profile, enabled="0")], [dict(profile, status="Installed")]):
            with self.assertRaises(ValueError):
                STORE["menu_details"](json.dumps(dict(automatic=True, apps=apps)), "second.desktop")


def check_dialog(api, apps, key):
    """Run the real Store dialog and QProcess, including two preferences writes."""
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton

    desktop = api["menu_desktop_id"](apps[key])
    assert desktop and api["menu_session"]()

    def inspect(qt):
        store = next(w for w in qt.topLevelWidgets() if w.objectName() == "store")
        store.resize(644, 404)
        next(b for b in store.group.buttons() if b.accessibleName() == "Installed").click()
        qt.processEvents()
        detail = next(b for b in store.scroll.findChildren(QPushButton)
                      if b.accessibleName() == "Details for " + apps[key].name)
        errors = []
        observations = []
        deadline = time.monotonic() + 35

        def advance():
            dialog = qt.activeModalWidget()
            try:
                assert dialog and time.monotonic() < deadline, "Timed out reading the integration profile"
                toggle, = [c for c in dialog.findChildren(QCheckBox) if c.text() == "Allow integration"]
                if not toggle.isEnabled():
                    QTimer.singleShot(50, advance)
                    return
                assert toggle.isVisible()
                # Read the independent native Settings transport after each
                # Store action. It must select the same application and policy.
                rows = subprocess.check_output(["/usr/bin/python3", "-I", str(HELPER), "rows"],
                                               timeout=15, text=True).splitlines()
                assert rows[0] == "1"
                row, = [line.split("\t") for line in rows[1:] if line.startswith(desktop + "\t")]
                assert len(row) == 8 and row[2] in api["MENU_STATES"]
                assert any(row[2] in label.text() for label in dialog.findChildren(QLabel))
                observations.append(toggle.isChecked())
                assert (row[4] == "1") == observations[-1]
                if len(observations) < 3:
                    toggle.click()
                    QTimer.singleShot(50, advance)
                    return
                dialog.accept()
            except BaseException as error:
                errors.append(error)
                if dialog:
                    dialog.reject()

        QTimer.singleShot(0, advance)
        detail.click()  # Starts the real nested dialog event loop.
        store.close()
        if errors:
            raise errors[0]
        assert observations == [True, False, True], observations
        return 0

    # Seed the interaction once the Store's QApplication has been created.
    with patch.object(QApplication, "exec", inspect):
        assert api["window"](apps) == 0


def guest():
    with tempfile.TemporaryDirectory() as scratch, patch.dict(
            os.environ, HOME=scratch, XDG_CONFIG_HOME=scratch + "/.config",
            XDG_CACHE_HOME=scratch + "/.cache", XDG_DATA_HOME=scratch + "/.local/share"):
        api = runpy.run_path("/tmp/luminux-store")
        with patch.dict(api["menu_session"].__globals__, MENU_HELPER=HELPER):
            apps = api["artcraft_catalog"]()
            assert len(apps) == 10 and all(app.installed for app in apps.values())
            data = subprocess.check_output(["/usr/bin/python3", "-I", str(HELPER), "list"], timeout=30)
            for app in apps.values():
                assert api["menu_details"](data, api["menu_desktop_id"](app))[1] is True, app.name
            check_dialog(api, apps, "photocraft")
            print("Verified ten installed Store profiles and PhotoCraft policy changes in the live Store dialog")


if __name__ == "__main__":
    if sys.argv[1:] == ["--store-ui"]:
        guest()
    else:
        unittest.main()
