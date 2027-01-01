#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline inventory and policy regressions, separate from the UI interaction tests."""
import json
import os
from pathlib import Path
import runpy
import statistics
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HELPER = Path(__file__).resolve().parents[1] / "app/src/main/assets/menu_integration.py"
api = runpy.run_path(str(HELPER))["run"].__globals__


class Policy(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.user = self.root / "user/applications"
        self.system = self.root / "system/applications"
        self.user.mkdir(parents=True)
        self.system.mkdir(parents=True)
        self.owners = {}
        self.exe = self.root / "editor"
        self.exe.write_bytes(b"#! /bin/sh\nexit 2\n")
        self.exe.chmod(0o755)
        paths = {k: self.root / k.lower() for k in ("RUNTIME", "CONFIG", "CACHE", "DPKG", "MODULE")}
        self.paths = paths
        paths["MODULE"].touch()
        paths["DPKG"].touch()
        override = patch.dict(api, **paths, directories=lambda: [self.user, self.system],
                              packages=lambda: self.owners)
        override.start()
        self.addCleanup(override.stop)
        self.run_helper = api["run"]
        self.entry = self.system / "org.editor.desktop"
        self.create(self.entry)

    def create(self, path, command=None, extra=""):
        path.write_text(f"[Desktop Entry]\nType=Application\nName=Document\nExec={command or self.exe} %f\n{extra}")
        self.owners[str(path)] = ["tools", "1.0", "libgtk-3-0t64 (>= 3.12)"]

    def rows(self, cmd="sync", arg=None):
        self.assertEqual(0, self.run_helper(cmd, arg))
        return json.loads(self.paths["CACHE"].read_text())["apps"]

    def test_migration_optout_upgrade_removal_reinstall_restore(self):
        original = self.entry.read_bytes()
        self.assertEqual(self.rows()[0]["toolkit"], "GTK 3")
        self.rows("disable", self.entry.name)
        self.paths["DPKG"].write_text("upgraded")
        self.owners[str(self.entry)][1:] = ["2.0", "libqt6core6t64"]
        row, = self.rows()
        self.assertEqual((False, "2.0", "Qt 6"), (row["enabled"], row["version"], row["toolkit"]))
        self.assertEqual(original, self.entry.read_bytes())
        self.entry.unlink()
        self.assertFalse(self.rows())
        self.entry.write_bytes(original)
        self.assertFalse(self.rows()[0]["enabled"])
        self.run_helper("prepare")
        policy = self.paths["RUNTIME"] / "policy"
        self.assertIn(api["key"]("editor") + "=true", policy.read_text())
        self.rows("restore")
        self.assertIn("automatic=false", policy.read_text())
        self.assertEqual(1, self.run_helper("allowed", self.entry.name))
        self.rows("automatic", "on")
        self.assertEqual(0, self.run_helper("allowed", self.entry.name))
        self.assertNotIn(api["key"]("editor"), policy.read_text())

    def test_warm_cache_and_unrelated_package_transaction(self):
        self.rows()
        before = api["stamp"](api["CACHE"])
        with patch.dict(api, libraries=lambda _: self.fail("ELF rescanned")):
            self.rows()
            self.assertEqual(api["stamp"](api["CACHE"]), before)
            self.paths["DPKG"].write_text("unrelated")
            self.rows()
        self.exe.write_text("changed")
        with patch.dict(api, libraries=lambda _: ["libKF6WindowSystem.so.6"]):
            self.assertEqual("KDE / Qt 6", self.rows()[0]["toolkit"])

    def test_cold_optout_and_binary_change_before_background_scan(self):
        self.rows("disable", self.entry.name)
        policy = api["RUNTIME"] / "policy"
        self.paths["CACHE"].unlink()
        with patch.dict(api, packages=lambda: self.fail("dpkg on startup")):
            self.run_helper("prepare")
            self.assertIn(api["key"]("editor") + "=true", policy.read_text())
            self.create(self.entry, "new-editor")
            self.run_helper("prepare")
            self.assertIn(api["key"]("new-editor") + "=true", policy.read_text())
        with patch.dict(os.environ, PATH=str(self.root)):
            self.assertEqual("GTK 3", self.rows()[0]["toolkit"])
            (self.root / "new-editor").symlink_to(self.exe)
            with patch.dict(api, libraries=lambda _: ["libqt6widgets"]):
                self.assertEqual("Qt 6", self.rows()[0]["toolkit"])

    def test_editor_reports_do_not_claim_verified_execution(self):
        self.entry.unlink()
        self.entry = self.system / "ai.storyteller.photocraft.desktop"
        self.create(self.entry, "photocraft")
        self.assertEqual("craft-menu", self.rows()[0]["route"])
        key = api["key"]("photocraft")
        event = self.paths["RUNTIME"] / (key + "-123-1.event")
        for state, expected in (("craft-exported", "PARTIAL"), ("craft-activated", "PARTIAL"),
                                ("craft-failed", "FAILED"), ("activated", "UNSUPPORTED")):
            event.write_text(state)
            self.assertEqual(api[expected], self.rows()[0]["status"])
        event.write_text("craft-activated")
        self.assertEqual(api["UNSUPPORTED"], self.rows("disable", self.entry.name)[0]["status"])

    def test_browser_and_custom_toolkits(self):
        for command, name, status in (("chromium", "Chromium", api["PARTIAL"]),
                                      ("java -jar Studio.jar", "Java / Swing", api["UNSUPPORTED"]),
                                      ("wine studio.exe", "Windows", api["UNSUPPORTED"]),
                                      ("firefox-esr", "Firefox", api["UNSUPPORTED"]),
                                      ("flatpak run org.demo", "Flatpak", api["UNSUPPORTED"])):
            self.create(self.entry, command)
            row, = self.rows()
            self.assertEqual((name, status), (row["toolkit"], row["status"]))

    def test_publisher_ownership_and_no_exec(self):
        malicious = self.user / self.entry.name
        marker = self.root / "unexpected"
        self.create(malicious, f'/bin/sh -c "touch {marker}"', "Hidden=true\n")
        self.assertEqual([], self.rows())
        self.create(malicious, f'/bin/sh -c "touch {marker}"')
        self.assertEqual(1, len(self.rows()))
        self.assertFalse(marker.exists())
        (self.user / "bad.desktop").write_bytes(b"\xff")
        (self.user / "bad\tname.desktop").write_text(self.entry.read_text())
        self.assertEqual(1, len(self.rows()))
        self.assertEqual(64, self.run_helper("disable", "../x"))
        self.assertEqual(64, self.run_helper("automatic", "no"))

    def test_no_claim_until_validated_dispatch_and_invalidate(self):
        self.assertEqual(api["PARTIAL"], self.rows()[0]["status"])
        event = api["RUNTIME"] / (api["key"]("editor") + "-23-1.event")
        for report, state in (("qt-imported", "PARTIAL"), ("qt-timeout", "FAILED"), ("qt-withdrawn", "FAILED"),
                              ("exporting", "PARTIAL"), ("timeout", "FAILED"), ("imported", "PARTIAL"),
                              ("activated", "FULL"), ("withdrawn", "FAILED"), ("activated", "FULL")):
            event.write_text(report)
            self.assertEqual(api[state], self.rows()[0]["status"])
        self.assertEqual(api["FULL"], self.rows("reapply")[0]["status"])
        self.paths["DPKG"].write_text("upgrade")
        self.owners[str(self.entry)][1] = "2"
        self.assertEqual(api["PARTIAL"], self.rows()[0]["status"])
        self.create(self.user / "secondary.desktop")
        event.write_text("activated")
        self.assertTrue(all(a["status"] == api["PARTIAL"] for a in self.rows()))
        self.run_helper("prepare")
        self.assertFalse(event.exists())
        api["MODULE"].unlink()
        self.assertEqual(api["FAILED"], self.rows()[0]["status"])

    def test_nested_launchers_and_cache_repair(self):
        nested = self.user / "wine/Programs"
        nested.mkdir(parents=True)
        self.create(nested / "Sketch.desktop", 'wine "Sketch.exe"')
        self.paths["CACHE"].write_text(json.dumps(dict(schema=1, profile=api["PROFILE_VERSION"],
                                                       owners={}, inventory=[None])))
        self.assertIn(("wine-Programs-Sketch.desktop", "Windows"),
                      [(a["id"], a["toolkit"]) for a in self.rows()])
        self.paths["CONFIG"].write_text("{")
        self.assertEqual(1, self.run_helper("allowed", self.entry.name))
        self.assertEqual("{", self.paths["CONFIG"].read_text())

    def test_elf(self):
        self.assertTrue(api["libraries"](Path(sys.executable)))
        for header in (b"", b"\x7fELF", b"\x7fELF\2\1" + b"\xff" * 80):
            self.exe.write_bytes(header)
            self.assertEqual([], api["libraries"](self.exe))
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        self.assertEqual([], api["libraries"](fifo))

    def test_debian_uninstalled_reference(self):
        import subprocess
        installer = runpy.run_path(str(HELPER.with_name("deb_installer.py")))
        for data, expected in (("unknown not-installed  ", None), ("deinstall config-files", None),
                               ("install installed arm64 2.0", ("arm64", "2.0")),
                               ("hold not-installed", False), ("install installed", False),
                               ("install unpacked arm64 1.0", False), ("", False)):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=data)):
                if expected is False:
                    with self.assertRaises(installer["Blocked"]):
                        installer["installed"]("geany")
                else:
                    self.assertEqual(expected, installer["installed"]("geany"))

    def test_session_boundaries(self):
        for uid, display in ((0, "cutefish-0"), (1000, "wayland-0")):
            with patch.object(os, "geteuid", return_value=uid), patch.dict(os.environ, WAYLAND_DISPLAY=display):
                self.assertEqual(64, api["main"](["restore"]))
        self.assertFalse(api["CONFIG"].exists())


def measure():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        with patch.dict(api, RUNTIME=root / "run", CACHE=root / "cache", CONFIG=root / "config"):
            samples = []
            for _ in range(11):
                start = time.perf_counter_ns()
                api["run"]("sync")
                samples.append((time.perf_counter_ns()-start) / 1e6)
            print("Host inventory", len(api["load"](api["CACHE"])["apps"]), "entries",
                  round(samples[0], 2), "ms cold", round(statistics.median(samples[1:]), 2), "ms warm median")


if __name__ == "__main__":
    measure()
    unittest.main()
