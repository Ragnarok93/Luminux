#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline release, package safety and runtime selection tests for T3 Code."""
import importlib.util
import io
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
import coding_t3 as t3


# API asset metadata at pingdotgg/t3code v0.1.18. Fixture packages below
# test unpacking already verified bytes, not these upstream binary downloads.
BASE = "https://github.com/pingdotgg/t3code/releases/download/v0.1.18/"
DEB = "T3-Code-0.1.18-arm64.deb"
TAR = "t3-0.1.18-linux-arm64.tar.gz"
ASSETS = [
    dict(name=DEB, browser_download_url=BASE + DEB, state="uploaded", size=208766236,
         digest="sha256:7aae330df9c76f5cd32a2cbc1acc56a996d16cf713ca82d5419f085116fc2b1a"),
    dict(name=TAR, browser_download_url=BASE + TAR, state="uploaded", size=181999740,
         digest="sha256:2ca70437fa3e5ab01db0c9f97a8d4a8e9cd5f774815522816536f1ba6ed09bb5"),
]
RELEASE = dict(tag_name="v0.1.18", assets=ASSETS, prerelease=False, draft=False)
ELF = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"
STEM = "t3-linux-arm64/"
APP = Path("/tmp/user directory/desktop/t3code")


def live_pair(cli):
    """Opt-in ARM64 smoke check. Keep the server's pairing data out of CI logs."""
    with tempfile.TemporaryDirectory() as home, selectors.DefaultSelector() as selector:
        env = dict(os.environ, T3CODE_HOME=home, **t3.LOCAL)
        proc = subprocess.Popen([*cli, *t3.START],
                                cwd=home, env=env, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            selector.register(proc.stdout, selectors.EVENT_READ)
            pending = bytearray()
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if selector.select(timeout=1):
                    chunk = os.read(proc.stdout.fileno(), 16384)
                    if not chunk:
                        # Public error classes and procfs dependencies only.
                        codes = re.findall(rb"(?:[E][A-Z_]{2,40}|[A-Za-z]+Error|[A-Za-z]+Exception|/proc/[a-z_/-]{1,64}|[a-z_]+\.node|uv_[a-z_]+)", pending)
                        print("T3 exit", proc.poll(), "diagnostic types", sorted(set(codes))[:30])
                        for line in pending.splitlines():
                            if b"error" in line.lower() and not any(
                                    x in line.lower() for x in (b"token", b"key", b"pair", b"auth", b"secret", b"url", b"http")):
                                print("T3 error", re.sub(rb"[a-zA-Z0-9_-]{20,}", b"[redacted]", line[:175]))
                                break
                        raise AssertionError(t3._failure(pending))
                    pending.extend(chunk)
                    link = t3._pairing(pending[:pending.rfind(b"\n") + 1])
                    if link:
                        origin = link.partition("/pair")[0]
                        second = subprocess.run([*cli, "auth", "pairing", "create", "--base-url", origin],
                                                cwd=home, env=env, capture_output=True,
                                                timeout=30, stdin=subprocess.DEVNULL)
                        fresh = t3._pairing(second.stdout)
                        if second.returncode or not fresh or fresh == link or not fresh.startswith(origin + "/"):
                            raise AssertionError("T3 could not refresh the loopback pairing link")
                        print("T3 issued and refreshed a loopback-only pairing URL", flush=True)
                        return
                    del pending[:-32768]
            raise AssertionError("T3 did not issue a loopback-only pairing URL within 60 seconds")
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=5)


def archive(path, files):
    with tarfile.open(path, "w:gz") as payload:
        for name, body in files:
            entry = tarfile.TarInfo(name)
            if body is None:
                entry.type = tarfile.SYMTYPE
                entry.linkname = "/tmp"
                payload.addfile(entry)
            else:
                entry.size = len(body)
                entry.mode = 0o6777
                payload.addfile(entry, io.BytesIO(body))


class Packages(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.dest = self.root / "stage"
        self.dest.mkdir()

    def test_fresh_stable_asset(self):
        for app, asset in zip(("t3", "t3-web"), ASSETS):
            fetch = Mock(return_value=RELEASE)
            manifest = t3.resolve(app, fetch)
            fetch.assert_called_once_with("https://api.github.com/repos/pingdotgg/t3code/releases/latest")
            self.assertEqual(manifest["url"], BASE + asset["name"])
            self.assertEqual(manifest["digest"], asset["digest"][7:])
            self.assertEqual(manifest["size"], asset["size"])
            self.assertEqual(manifest["version"], "0.1.18")

    def test_reject_substitutions(self):
        for altered in (None, [], dict(RELEASE, prerelease=True), dict(RELEASE, tag_name="v0.1.18-rc"),
                        dict(RELEASE, assets=ASSETS * 2), dict(RELEASE, assets=None)):
            with self.assertRaises(RuntimeError):
                t3.resolve("t3", Mock(return_value=altered))
        for change in (dict(name=DEB.replace("arm64", "amd64")), dict(size=1 << 32),
                       dict(browser_download_url="https://other.invalid/" + DEB),
                       dict(digest=None), dict(digest="sha256:00"), dict(state="open")):
            with self.assertRaises(RuntimeError):
                t3.resolve("t3", Mock(return_value=dict(RELEASE, assets=[dict(ASSETS[0], **change)])))

    def test_debian_desktop_without_postinstall(self):
        package = self.root / "deb"
        control = package / "DEBIAN"
        control.mkdir(parents=True)
        (control / "control").write_text("Package: t3code\nVersion: 0.1.18\nArchitecture: arm64\n"
                                         "Maintainer: Fixture <fixture@example.org>\nDescription: fixture\n")
        (control / "postinst").write_text("#!/bin/sh\nexit 1\n")
        (control / "postinst").chmod(0o755)
        desktop = package / "opt/T3 Code (Beta)"
        (desktop / "resources").mkdir(parents=True)
        (desktop / "resources/app.asar").write_text("server")
        (desktop / "t3code").write_bytes(ELF)
        (desktop / "t3code").chmod(0o755)
        (desktop / "chrome-sandbox").write_text("setuid helper")
        (package / "usr/bin").mkdir(parents=True)
        (package / "usr/bin/t3code").symlink_to("/opt/T3 Code (Beta)/t3code")
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", package, self.root / DEB],
                       check=True, stdout=subprocess.DEVNULL)
        result = t3.extract("t3", self.root / DEB, self.dest, t3.resolve("t3", lambda _: RELEASE))
        self.assertEqual(result, "desktop/t3code")
        self.assertEqual((self.dest / result).read_bytes(), ELF)
        self.assertFalse((self.dest / "desktop/chrome-sandbox").exists())
        self.assertFalse((self.dest / "usr").exists())
        self.assertFalse((self.dest / "DEBIAN").exists())

    def test_server_with_native_sidecars(self):
        archive(self.root / TAR, [(STEM + "t3", ELF), (STEM + "client/index.html", b"ok"),
                                  (STEM + "lib/libatomic.so.1", b"library")])
        result = t3.extract("t3-web", self.root / TAR, self.dest, t3.resolve("t3-web", lambda _: RELEASE))
        self.assertEqual(result, "t3")
        self.assertEqual(stat.S_IMODE((self.dest / result).stat().st_mode), 0o700)
        self.assertEqual((self.dest / "client/index.html").read_bytes(), b"ok")

    def test_older_versioned_folder_and_no_mixed_trees(self):
        original = TAR.removesuffix(".tar.gz") + "/"
        manifest = t3.resolve("t3-web", lambda _: RELEASE)
        archive(self.root / TAR, [(original + "t3", ELF), (STEM + "client/index.html", b"ok")])
        with self.assertRaisesRegex(RuntimeError, "layout"):
            t3.extract("t3-web", self.root / TAR, self.dest, manifest)
        (self.dest / "t3").unlink()
        archive(self.root / TAR, [(original + "t3", ELF), (original + "client/index.html", b"ok"),
                                  (original + "lib/libatomic.so.1", b"library")])
        self.assertEqual(t3.extract("t3-web", self.root / TAR, self.dest, manifest), "t3")

    def test_reject_unsafe_and_unusable_payloads(self):
        for name, body in (("invalid/t3", ELF), (STEM + "../escape", b""), ("/outside", b""),
                           (STEM + "link", None), (STEM + "too-large", bytes(300))):
            archive(self.root / TAR, [(name, body)])
            with patch.object(t3, "MAX_PAYLOAD", 256), self.assertRaises(RuntimeError):
                t3.extract("t3-web", self.root / TAR, self.dest, t3.resolve("t3-web", lambda _: RELEASE))
        self.assertFalse((self.root / "escape").exists())
        archive(self.root / TAR, [(STEM + "t3", ELF[:18] + b"\x3e\x00"), (STEM + "client/index.html", b"ok"),
                                  (STEM + "lib/libatomic.so.1", b"library")])
        with self.assertRaisesRegex(RuntimeError, "ARM64"):
            t3.extract("t3-web", self.root / TAR, self.dest, t3.resolve("t3-web", lambda _: RELEASE))


class Session(unittest.TestCase):
    @patch("subprocess.Popen")
    def test_interrupted_desktop_stops_only_owned_child(self, popen):
        process = popen.return_value.__enter__.return_value
        process.stderr.read1.side_effect = KeyboardInterrupt
        process.poll.return_value = None
        with self.assertRaises(KeyboardInterrupt):
            t3._desktop(APP, {})
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)
        process.kill.assert_not_called()
        self.assertNotIn("--no-sandbox", popen.call_args.args[0])

    @unittest.skipUnless(importlib.util.find_spec("PyQt6"), "Requires the Cutefish Qt packages")
    def test_web_server_window(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication, QPushButton
        qt = QApplication.instance() or QApplication(["web-test"])
        url = "http://127.0.0.1:3773/pair#token="
        # A split URL must not be accepted until complete. A second copy
        # should request a new pairing URL, not reuse a consumed token.
        fixture = """
import sys, time
if sys.argv[1:] == ["start", "--host", "127.0.0.1", "--no-browser"]:
    print("  pairingUrl: http://127.0.0.1:3773/pair#token=start", end="", flush=True)
    time.sleep(.1)
    print("up", flush=True)
    time.sleep(20)
elif sys.argv[1:] == ["auth", "pairing", "create", "--base-url", "http://127.0.0.1:3773"]:
    print("Pair URL: http://127.0.0.1:3773/pair#token=fresh")
"""
        history = []

        def check():
            for window in qt.topLevelWidgets():
                if window.windowTitle() != "T3 Code · Local server":
                    continue
                buttons = {b.text(): b for b in window.findChildren(QPushButton)}
                copy = buttons["Copy pairing link"]
                if copy.isEnabled():
                    if len(history) < 2:
                        history.append(qt.clipboard().text())
                        copy.click()
                    else:
                        history.append(qt.clipboard().text())
                        buttons["Stop"].click()

        poll = QTimer()
        poll.timeout.connect(check)
        poll.start(20)
        qt.clipboard().clear()
        QTimer.singleShot(5000, qt.quit)
        t3._web([sys.executable, "-c", fixture], {}, "")
        poll.stop()
        self.assertEqual(history, ["", url + "startup", url + "fresh"])

    def test_only_local_pairing_links(self):
        url = b"http://127.0.0.1:3773/pair#token=abc_45"
        self.assertEqual(t3._pairing(b"server ready\nPairing URL: " + url + b"\r\n"), url.decode())
        for other in (url.replace(b"127.0.0.1", b"192.168.0.1"), url.replace(b"3773", b"99999"),
                      url + b" extra", url.replace(b"127.0.0.1", b"127.0.0.1@other.invalid")):
            self.assertIsNone(t3._pairing(b"Pairing URL: " + other + b"\n"))

    def test_private_handoff_and_diagnostics(self):
        url = "http://127.0.0.1:3773/pair#token=secret"
        with tempfile.TemporaryDirectory() as tmp:
            page = t3._handoff(tmp, url)
            self.assertEqual(stat.S_IMODE(page.stat().st_mode), 0o600)
            self.assertNotIn("secret", page.as_uri())
            self.assertIn(url, page.read_text())
            with self.assertRaises(ValueError):
                t3._handoff(tmp, url + '"><script>')
        for error in ("uv_interface_addresses", "server already owns", "EACCES", "secret"):
            self.assertNotIn("secret", t3._failure((error + " " + url).encode()))

    @patch("os.geteuid", return_value=1000)
    @patch.object(t3, "_web")
    @patch.object(t3, "_desktop")
    def test_sessions(self, native, web, uid):
        env = dict(LUMINUX_PIDS="private", ELECTRON_DISABLE_SANDBOX="1", T3CODE_LAN="true")
        native.return_value = True
        t3.launch("t3", APP, env)
        native.assert_called_once()
        web.assert_not_called()
        self.assertNotIn("ELECTRON_DISABLE_SANDBOX", native.call_args.args[1])
        self.assertEqual(native.call_args.args[1]["T3CODE_DISABLE_AUTO_UPDATE"], "true")
        native.return_value = False
        t3.launch("t3", APP, env)
        cli, run_env, reason = web.call_args.args
        self.assertEqual(cli, ["/usr/bin/env", "ELECTRON_RUN_AS_NODE=1", str(APP),
                               str(APP.parent / "resources/app.asar/apps/server/dist/bin.mjs")])
        self.assertEqual(run_env["T3CODE_LAN"], "false")
        self.assertTrue(reason)
        native.reset_mock()
        t3.launch("t3", APP, {})
        self.assertIn("PRoot", web.call_args.args[2])
        t3.launch("t3-web", APP, env)
        native.assert_not_called()
        self.assertEqual(web.call_args.args[0], [str(APP)])
        uid.return_value = 0
        with self.assertRaises(RuntimeError):
            t3.launch("t3", APP, env)


if __name__ == "__main__":
    unittest.main()
