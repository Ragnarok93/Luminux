#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline release, package safety and runtime selection tests for T3 Code."""
import importlib.util
import io
import os
from pathlib import Path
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
                        raise AssertionError(t3._failure(pending, proc.poll()))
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
                        # Both PRoot and chroot must preserve private mode
                        # and allow the launcher to expire an unread marker.
                        for value in (link, fresh):
                            try:
                                if not t3.request_window(value):
                                    raise AssertionError("Could not queue a private T3 window")
                                if (stat.S_IMODE(t3.WINDOW_REQUEST.stat().st_mode) != 0o600 or
                                        t3.WINDOW_REQUEST.read_bytes() != value.encode("ascii")):
                                    raise AssertionError("Incorrect T3 window handoff")
                            finally:
                                t3._expire_requests(force=True)
                            if t3.WINDOW_REQUEST.exists():
                                raise AssertionError("T3 did not clean up a private window request")
                        print("Verified T3 loopback pairing, private marker, expiry and refresh", flush=True)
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
    @patch.object(Path, "is_file", return_value=True)
    @patch("subprocess.Popen")
    def test_retry_only_protected_graphics(self, popen, files):
        env = {"LUMINUX_BROWSER_GPU": "xclipse"}
        child = popen.return_value.__enter__.return_value
        child.stderr.read1.side_effect = [b"GPU process launch failed", b"", b""]
        child.wait.side_effect = [1, 0]
        self.assertTrue(t3._desktop(APP, env))
        self.assertEqual(popen.call_count, 2)
        self.assertIn("--use-angle=vulkan", popen.call_args_list[0].args[0])
        self.assertIn("--disable-gpu", popen.call_args_list[1].args[0])
        for call in popen.call_args_list:
            self.assertIn("--gpu-sandbox-failures-fatal", call.args[0])
            self.assertNotIn("--no-sandbox", call.args[0])
        popen.reset_mock()
        child.stderr.read1.side_effect = [b"No usable sandbox. GPU process failed. secret", b""]
        child.wait.side_effect = [1]
        with self.assertRaisesRegex(t3.DesktopUnavailable, "browser sandbox") as error:
            t3._desktop(APP, env)
        self.assertNotIn("secret", str(error.exception))
        popen.assert_called_once()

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
                if not window.isVisible() or window.windowTitle() != "T3 Code · Local server":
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
        deadline = QTimer()
        deadline.timeout.connect(qt.quit)
        deadline.start(5000)
        with patch.object(t3, "BROWSER", "/missing/linux/browser"):
            t3._web([sys.executable, "-c", fixture], {}, "")
        poll.stop()
        deadline.stop()
        self.assertEqual(history, ["", url + "startup", url + "fresh"])

    def test_window_marker_is_private_exclusive_temporary_and_identity_checked(self):
        url = "http://127.0.0.1:3773/pair#token=EXAMPLE-Token_2"
        with tempfile.TemporaryDirectory() as tmp, patch.object(t3, "WINDOW_REQUEST", Path(tmp) / "request"):
            marker = t3.WINDOW_REQUEST
            for invalid in (url + "\n", url + "&query=extra", url.replace("3773", "1023"),
                            url.replace("3773", "65536"), url.replace("3773", "03773"),
                            url.replace("127.0.0.1", "example.com"), url.replace("127.0.0.1", "127.0.0.1@host"),
                            url.replace("EXAMPLE", "%20"), url.partition("=")[0] + "=short"):
                self.assertFalse(t3.request_window(invalid))
                self.assertFalse(marker.exists())
            self.assertTrue(t3.request_window(url))
            self.assertEqual(marker.read_bytes(), url.encode("ascii"))
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
            self.assertFalse(t3.request_window(url + "another"))
            self.assertEqual(marker.read_bytes(), url.encode("ascii"))
            with patch("time.monotonic", return_value=time.monotonic() + 61):
                t3._expire_requests()
            self.assertFalse(marker.exists())
            self.assertTrue(t3.request_window(url))
            marker.unlink()  # Simulate Android acknowledging this request.
            marker.write_text("another window")
            t3._expire_requests(force=True)
            self.assertEqual(marker.read_text(), "another window")
            marker.unlink()
            marker.symlink_to(Path(tmp) / "elsewhere")
            self.assertFalse(t3.request_window(url))
            self.assertTrue(marker.is_symlink())
            self.assertFalse(marker.exists())
            marker.unlink()
            self.assertTrue(t3.request_window(url))
            t3._expire_requests(force=True)
            self.assertFalse(marker.exists())
            self.assertFalse(t3._requests)

    @unittest.skipUnless(importlib.util.find_spec("PyQt6"), "Requires the Cutefish Qt packages")
    def test_cutefish_browser_first_and_explicit_luminux_retry(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtCore import QProcess, QTimer
        from PyQt6.QtWidgets import QApplication, QPushButton
        qt = QApplication.instance() or QApplication(["handoff-test"])
        ready = Mock(return_value=True)
        fixture = """
import sys, time
if sys.argv[1] == "start":
    print("Pair URL: http://192.168.1.2:3344/pair#token=other")
    print("Pair URL: http://127.0.0.1:3344/pair#token=start", end="", flush=True)
    time.sleep(.08)
    print("uplink", flush=True)
    print("Pair URL: http://127.0.0.1:3344/pair#token=duplicate", flush=True)
    time.sleep(10)
elif sys.argv[1:] == ["auth", "pairing", "create", "--base-url", "http://127.0.0.1:3344"]:
    print("Pair URL: http://127.0.0.1:3344/pair#token=freshlink")
"""
        launches = []
        def opened(program, args):
            launches.append((program, args, ready.call_count, t3.valid_browser_target(args[1])))
            return True

        def retry():
            if ready.called:
                qt.quit()
            elif launches:
                for window in qt.topLevelWidgets():
                    if window.isVisible() and window.windowTitle() == "T3 Code · Local server":
                        for button in window.findChildren(QPushButton):
                            if button.text() == "Open in Luminux" and button.isVisible() and button.isEnabled():
                                button.click()

        poll = QTimer()
        poll.timeout.connect(retry)
        poll.start(30)
        deadline = QTimer()
        deadline.timeout.connect(qt.quit)
        deadline.start(5000)
        qt.clipboard().clear()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_RUNTIME_DIR=tmp), \
                patch.object(t3, "BROWSER", sys.executable), patch.object(QProcess, "startDetached", opened):
            t3._web([sys.executable, "-c", fixture], dict(XDG_RUNTIME_DIR=tmp, LUMINUX_PIDS="shared"),
                    "", on_ready=ready)
            self.assertFalse(list(Path(tmp).glob("luminux-t3-*.html")))
        poll.stop()
        deadline.stop()
        self.assertEqual(len(launches), 1)
        program, args, queued, valid = launches[0]
        self.assertEqual(program, sys.executable)
        self.assertEqual(queued, 0)
        self.assertTrue(valid)
        self.assertEqual(args[0], "--t3")
        self.assertTrue(args[1].startswith("file:"))
        self.assertNotIn("startuplink", str(args))
        self.assertEqual([call.args[0] for call in ready.call_args_list],
                         ["http://127.0.0.1:3344/pair#token=freshlink"])
        self.assertEqual(qt.clipboard().text(), "")

    @unittest.skipUnless(importlib.util.find_spec("PyQt6"), "Requires the Cutefish Qt packages")
    def test_bundled_failure_keeps_diagnostic_and_offers_standalone(self):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
        qt = QApplication.instance() or QApplication(["failure-test"])
        fixture = "import sys; print('EACCES /home/private-name token=secret', file=sys.stderr); sys.exit(1)"
        messages = []

        def check():
            for window in qt.topLevelWidgets():
                if not window.isVisible() or window.windowTitle() != "T3 Code · Local server":
                    continue
                if any(b.text() == "Close" for b in window.findChildren(QPushButton)):
                    messages.extend(l.text() for l in window.findChildren(QLabel) if l.isVisible())
                    window.close()

        poll = QTimer()
        poll.timeout.connect(check)
        poll.start(30)
        deadline = QTimer()
        deadline.timeout.connect(qt.quit)
        deadline.start(5000)
        t3._web([sys.executable, "-c", fixture], {}, "", bundled=True)
        poll.stop()
        deadline.stop()
        report = " ".join(messages)
        self.assertIn("denied", report)
        self.assertIn("Install T3 Code Web", report)
        self.assertNotIn("private-name", report)
        self.assertNotIn("secret", report)

    def test_only_local_pairing_links(self):
        url = b"http://127.0.0.1:3773/pair#token=abc_45"
        self.assertEqual(t3._pairing(b"server ready\nPairing URL: " + url + b"\r\n"), url.decode())
        for other in (url.replace(b"127.0.0.1", b"192.168.0.1"), url.replace(b"3773", b"99999"),
                      url.replace(b"3773", b"80"),
                      url + b" extra", url.replace(b"127.0.0.1", b"127.0.0.1@other.invalid")):
            self.assertIsNone(t3._pairing(b"Pairing URL: " + other + b"\n"))

    def test_only_private_t3_browser_targets(self):
        origin = "http://127.0.0.1:3773"
        pairing = origin + "/pair#token=privatelink"
        self.assertTrue(t3.valid_browser_target(origin))
        for target in (pairing, "file:///etc/passwd", "--no-sandbox", origin + "@host",
                       origin + "?query", origin.replace("3773", "65536"), origin.replace("3773", "0321")):
            self.assertFalse(t3.valid_browser_target(target))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_RUNTIME_DIR=tmp):
            page = t3._handoff(tmp, pairing)
            uri = page.as_uri()
            self.assertTrue(t3.valid_browser_target(uri))
            self.assertFalse(t3.valid_browser_target(uri + "?query"))
            page.chmod(0o644)
            self.assertFalse(t3.valid_browser_target(uri))
            page.chmod(0o600)
            data = page.read_text()
            page.write_text(data + "<script></script>")
            self.assertFalse(t3.valid_browser_target(uri))
            page.write_text(data.replace("127.0.0.1", "example.org"))
            self.assertFalse(t3.valid_browser_target(uri))
            page.write_text(data)
            target = page.rename(Path(tmp) / "other.html")
            page.symlink_to(target)
            self.assertFalse(t3.valid_browser_target(uri))

    def test_private_handoff_and_diagnostics(self):
        url = "http://127.0.0.1:3773/pair#token=secret"
        with tempfile.TemporaryDirectory() as tmp:
            page = t3._handoff(tmp, url)
            self.assertEqual(stat.S_IMODE(page.stat().st_mode), 0o600)
            self.assertNotIn("secret", page.as_uri())
            self.assertIn(url, page.read_text())
            with self.assertRaises(ValueError):
                t3._handoff(tmp, url + '"><script>')
            Path(tmp).chmod(0o755)
            with self.assertRaises(ValueError):
                t3._handoff(tmp, url)
        for error in ("uv_interface_addresses", "server already owns", "EACCES", "secret"):
            self.assertNotIn("secret", t3._failure((error + " " + url).encode()))
        self.assertIn("already open", t3._failure(b"A T3 Code server is already running for a private path"))
        self.assertIn("system call", t3._failure(b"", -signal.SIGSYS))
        self.assertIn("status 47", t3._failure(b"private data", 47))

    @patch("os.geteuid", return_value=1000)
    @patch.object(t3, "_web")
    @patch.object(t3, "_desktop")
    def test_standalone_after_electron_startup_failure(self, native, web, uid):
        server = Path("/home/user/standalone/t3")
        ready = Mock()
        env = dict(LUMINUX_PIDS="shared", T3CODE_HOST="0.0.0.0", T3CODE_DEV_ALLOWED_ORIGINS="*",
                   ELECTRON_NO_ASAR="1", ELECTRON_DISABLE_SANDBOX="1")
        for failure in (OSError("/private/path"), t3.DesktopUnavailable("Browser sandbox unavailable.")):
            native.side_effect = failure
            t3.launch("t3", APP, env, standalone=server, on_ready=ready)
            cli, values, reason = web.call_args.args
            self.assertEqual(cli, [str(server)])
            self.assertNotIn("/private", reason)
            self.assertNotIn("T3CODE_HOST", values)
            self.assertNotIn("T3CODE_DEV_ALLOWED_ORIGINS", values)
            self.assertNotIn("ELECTRON_NO_ASAR", values)
            self.assertNotIn("ELECTRON_DISABLE_SANDBOX", values)
            self.assertIs(web.call_args.kwargs["on_ready"], ready)
            self.assertFalse(web.call_args.kwargs["bundled"])
        native.reset_mock()
        t3.launch("t3", APP, {}, standalone=server)
        native.assert_not_called()
        self.assertEqual(web.call_args.args[0], [str(server)])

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
        self.assertTrue(web.call_args.kwargs["bundled"])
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
