#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline coding tool lifecycle tests. No network, credentials or live binaries."""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
sys.path.insert(0, str(ASSETS))


def elf(machine=183):
    return struct.pack("<4sBBB9xHHI40x", b"\x7fELF", 2, 1, 1, 3, machine, 1)


def archive(*entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, payload in entries:
            item = tarfile.TarInfo(name)
            item.mode = 0o6755  # The installer must not preserve privileged bits.
            if isinstance(payload, bytes) and payload in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
                item.type, item.linkname = payload, "../outside"
                tar.addfile(item)
            else:
                item.size = len(payload)
                tar.addfile(item, io.BytesIO(payload))
    return buffer.getvalue()


class BrowserLogin(unittest.TestCase):
    def setUp(self):
        from importlib.machinery import SourceFileLoader
        loader = SourceFileLoader("login_browser", "/tmp/luminux-browser")
        spec = importlib.util.spec_from_loader(loader.name, loader)
        self.browser = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.browser)
        self.url = ("https://auth.openai.com/oauth/authorize?client_id=example&response_type=code&"
                    "redirect_uri=http%3A%2F%2Flocalhost%3A1455%2Fauth%2Fcallback&state=example_state&"
                    "code_challenge=" + "A"*43 + "&code_challenge_method=S256&originator=opencode")

    def test_hardware_browser_keeps_sandbox_and_guest_driver_across_retry_and_links(self):
        b = self.browser
        browser = b.BROWSERS["chromium"]
        with patch.dict(os.environ, WAYLAND_DISPLAY="cutefish-0", LUMINUX_BROWSER_GPU="xclipse",
                        LUMINUX_CLIENT_GL="zink", MESA_VK_WSI_DEBUG="noshm", MESA_SHADER_CACHE_DISABLE="false",
                        __EGL_VENDOR_LIBRARY_FILENAMES="/tmp/luminux-egl.json", VK_DRIVER_FILES="/untrusted"), \
                patch.object(b, "arm64", return_value=True), patch.object(b, "native_frame"), \
                patch.object(b, "report"), patch.object(Path, "is_file", return_value=True) as exists, \
                patch.object(b.subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.stderr.read1.side_effect = [b"GPU process launch failed", b"", b""]
            process.wait.side_effect = [1, 0]
            self.assertEqual(b.protected_launch(browser, ["about:blank"]), ("", "ok", "vulkan"))
            self.assertEqual(popen.call_count, 2)
            for retry, call in enumerate(popen.call_args_list):
                flags, env = call.args[0], call.kwargs["env"]
                self.assertEqual(flags[-1], "about:blank")
                self.assertIn("--gpu-sandbox-failures-fatal", flags)
                self.assertIn("--use-angle=vulkan", flags)
                self.assertIn("--disable-software-rasterizer", flags)
                self.assertFalse({"--disable-gpu", "--disable-gpu-compositing", "--no-sandbox"} & set(flags))
                self.assertEqual("--disable-gpu-shader-disk-cache" in flags, bool(retry))
                self.assertEqual(env["VK_DRIVER_FILES"], "/tmp/guest-vk.json")
                self.assertEqual(env["MESA_VK_WSI_DEBUG"], "noshm")
                self.assertEqual(env["__EGL_VENDOR_LIBRARY_FILENAMES"], "/tmp/luminux-egl.json")
            with patch.object(b.subprocess, "run") as launch:
                launch.return_value.returncode = 0
                self.assertEqual(b.launch_link("firefox-esr", self.url), "")
                firefox = launch.call_args.kwargs["env"]
                self.assertEqual(firefox["GALLIUM_DRIVER"], "zink")
                self.assertEqual(firefox["VK_DRIVER_FILES"], "/tmp/guest-vk.json")
                self.assertEqual(firefox["__EGL_VENDOR_LIBRARY_FILENAMES"], "/tmp/luminux-egl.json")
            popen.reset_mock()
            exists.return_value = False
            self.assertEqual(b.protected_launch(browser, [])[1:], ("gpu", "vulkan"))
            popen.assert_not_called()

    def test_native_frame_defaults_are_scoped_and_preserve_existing_profiles(self):
        b = self.browser
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(XDG_CURRENT_DESKTOP="Cutefish", WAYLAND_DISPLAY="cutefish-0", XDG_CONFIG_HOME=tmp,
                       XDG_SESSION_TYPE="wayland", LUMINUX_CATALOG_INSTALL="1")
            chrome = b.BROWSERS["chromium"]
            data = Path(tmp) / "chromium"
            prefs = data / "Default/Preferences"
            b.native_frame(chrome, dict(env, WAYLAND_DISPLAY="wayland-1"))
            b.native_frame(chrome, dict(env, XDG_CURRENT_DESKTOP="LXQt"))
            b.native_frame(chrome, dict(env, XDG_SESSION_TYPE="x11"))
            b.native_frame(chrome, dict(env, LUMINUX_CATALOG_INSTALL="0"))
            self.assertFalse(data.exists())
            b.native_frame(chrome, env)
            self.assertEqual(prefs.read_text(), '{"browser":{"custom_chrome_frame":false}}')
            existing = data / "Profile 1/Preferences"
            existing.parent.mkdir()
            original = r'{"browser": { "homepage":"\u003C", "value":12003456789012345678 }}'
            existing.write_text(original)
            chosen = '{"browser":{"custom_chrome_frame":true}}'
            prefs.write_text(chosen)
            lock = data / "SingletonLock"
            lock.symlink_to("host-123")
            b.native_frame(chrome, env)
            self.assertEqual(existing.read_text(), original)
            lock.unlink()
            b.native_frame(chrome, env)
            self.assertEqual(existing.read_text().replace('"custom_chrome_frame":false,', ''), original)
            self.assertEqual(prefs.read_text(), chosen)
            old = existing.stat()
            b.native_frame(chrome, env)
            self.assertTrue(os.path.samestat(old, existing.stat()))
            prefs.write_text("invalid")
            existing.unlink()
            existing.symlink_to(prefs)
            b.native_frame(chrome, env)
            self.assertTrue(existing.is_symlink())
            self.assertEqual(prefs.read_text(), "invalid")
            once = Path(tmp) / "temporary"
            b.native_frame(b.BROWSERS["brave-browser"], env, once)
            self.assertIn('"custom_chrome_frame":false', (once / "Default/Preferences").read_text())
            self.assertFalse((Path(tmp) / "BraveSoftware").exists())

    def test_sign_in_stays_in_cutefish_even_with_old_phone_preferences(self):
        b = self.browser
        vm = SimpleNamespace(installed=lambda: True, launch=Mock(return_value=True))
        installed = {"chromium": "Chromium", "firefox-esr": "Firefox ESR", "org.gnome.Epiphany": "Web"}
        with patch.dict(os.environ, LUMINUX_AI_BROWSER="1", LUMINUX_KVM="1", LUMINUX_PIDS="shared"), \
                patch.dict(sys.modules, kvm_session=vm), \
                patch.object(b, "installed_browsers", return_value=installed), \
                patch.object(b, "default_browser") as preferred, \
                patch.object(b, "launch_link", return_value="") as launch:
            for name in ("", "chromium", "firefox-esr", "org.gnome.Epiphany"):
                preferred.return_value = name
                self.assertEqual(b.route_link(self.url), 0)
                launch.assert_called_with(name if name == "org.gnome.Epiphany" else "firefox-esr", self.url)
            preferred.return_value = "chromium"
            os.environ.update(LUMINUX_PIDS="private", LUMINUX_BROWSER_NS="ready")
            self.assertEqual(b.route_link(self.url), 0)
            launch.assert_called_with("chromium", self.url)
            vm.launch.assert_not_called()
        for url in ("https://example.org", "http://localhost:1455/auth/callback?code=test",
                    self.url+"&state=bad", self.url.replace("localhost","external.site"),
                    self.url+"&access_token=test", self.url+"#fragment"):
            self.assertFalse(b.auth_candidate(url))

    def test_firefox_apps_never_use_a_general_browser_or_guest(self):
        import coding_t3
        import coding_tools
        b = self.browser
        url = "http://127.0.0.1:3773/pair#token=fixture_link"
        vm = SimpleNamespace(installed=lambda: True, launch=Mock(return_value=True))
        firefox = SimpleNamespace(launch=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, kvm_session=vm, coding_firefox=firefox), \
                patch.dict(os.environ, XDG_RUNTIME_DIR=tmp, LUMINUX_KVM="1", LUMINUX_PIDS="shared"), \
                patch.object(b, "route_link") as general:
            target = coding_t3._handoff(tmp, url).as_uri()
            self.assertEqual(b.ai_action(["--t3", url]), 64)
            self.assertEqual(b.ai_action(["--ai", "unknown"]), 64)
            firefox.launch.assert_not_called()
            for pids in ("shared", "private", ""):
                with patch.dict(os.environ, LUMINUX_PIDS=pids):
                    self.assertEqual(b.ai_action(["--t3", target]), 0)
                    firefox.launch.assert_called_with("t3", target)
                    self.assertNotIn("fixture_link", str(firefox.launch.call_args))
                    for key, site in coding_tools.CHAT_URLS.items():
                        self.assertEqual(b.ai_action(["--ai", key]), 0)
                        firefox.launch.assert_called_with(key, site)
            vm.launch.assert_not_called()
            general.assert_not_called()

    def test_codex_private_input_requires_a_known_provider_and_grant(self):
        b = self.browser
        with patch.object(b, "login", return_value=0) as launch:
            for url in (self.url, "https://auth.openai.com/codex/device"):
                with patch.object(b.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(url.encode()))):
                    self.assertEqual(b.ai_action(["--codex"]), 0)
                    launch.assert_called_with(url)
            launch.reset_mock()
            for url in (self.url + "&state=another", self.url.replace("localhost", "example.org"),
                        self.url.replace("auth.openai.com", "example.org"), self.url + "#fragment",
                        "https://github.com/login/device", self.url + "x" * 8193):
                with patch.object(b.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(url.encode()))):
                    self.assertEqual(b.ai_action(["--codex"]), 64)
            launch.assert_not_called()

    def test_codex_finishes_on_the_same_loopback_address_without_forwarding_query(self):
        import http.server
        import threading
        captured = []
        class Callback(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                captured.append(self.path)
                self.send_response(302 if self.path.startswith("/auth/") else 200)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/success?discard=secret")
                self.end_headers()
            def log_message(self, *args):
                pass
        with http.server.HTTPServer(("127.0.0.1",0),Callback) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                expected = ("127.0.0.1", server.server_port, "/auth/callback", None)
                resource = "/auth/callback?state=fixture&code=synthetic"
                self.assertTrue(self.browser._send_local_return(expected, resource, time.monotonic()+5))
                self.assertEqual(captured, [resource, "/success"])
            finally:
                server.shutdown()

    def test_local_callback_end_to_end(self):
        import http.server
        import threading
        import urllib.parse
        captured = []
        class Listener(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                captured.append(self.path)
                self.send_response(200)
                self.end_headers()
            def log_message(self,*args):
                pass
        with http.server.HTTPServer(("127.0.0.1",0),Listener) as server:
            server.timeout = 4
            thread = threading.Thread(target=server.handle_request,daemon=True)
            thread.start()
            origin = f"http://127.0.0.1:{server.server_port}"
            target = self.url.replace("localhost%3A1455",urllib.parse.quote(origin[7:],safe=""))
            spec = self.browser.recovery_request(target)
            path = "/auth/callback?code=fixture%2Bonly&state=example_state"
            resource = self.browser._recovery_path(spec,origin+path)
            self.assertEqual(resource,path)
            self.assertTrue(self.browser._send_local_return(spec,resource,time.monotonic()+5))
            thread.join(5)
            self.assertEqual(captured,[path])


    def test_recovery_requires_a_single_loopback_redirect_and_state(self):
        from urllib.parse import quote
        spec = self.browser.recovery_request
        auth = "https://auth.openai.com/oauth/authorize?state=attempt123&redirect_uri="
        endpoint = "http://localhost:1455/auth/callback"
        request = auth + quote(endpoint, safe="")
        self.assertIsNotNone(spec(request))
        self.assertNotIn("attempt123", repr(spec(request)))
        for wrong in ("https://localhost:1455/auth/callback", "myapp://callback",
                      "http://127.0.0.1:80/", "http://localhost/", "http://[::1]:65536/",
                      "http://localhost:1455//other", "http://localhost:1455/a/../callback",
                      "http://localhost:1455/?extra=1", "http://user@localhost:1455/",
                      "http://localhost.example.org:1455/", "http://localhost:1455/%2f"):
            self.assertIsNone(spec(auth + quote(wrong, safe="")))
        for wrong in (request.replace("https://", "http://"), request + "#x",
                      request.replace("state=attempt123&", ""), request.replace("attempt123", ""),
                      request + "&%73tate=attempt123", request + "&redirect_uri=" + quote(endpoint)):
            self.assertIsNone(spec(wrong))

    def test_recovery_paste_must_match_the_original_request(self):
        from urllib.parse import quote
        browser = self.browser
        auth = "https://auth.openai.com/oauth/authorize?state=a%2Bb%2F321&redirect_uri="
        endpoint = "http://localhost:1455/auth/callback"
        expected = browser.recovery_request(auth + quote(endpoint, safe=""))
        query = "?code=one%2Btwo%2Fthree&state=a%2Bb%2F321&scope=openid+email"
        pasted = endpoint + query
        self.assertEqual(browser._recovery_path(expected, pasted), "/auth/callback" + query)
        for wrong in (pasted.replace("localhost", "127.0.0.1"), pasted.replace("1455", "1456"),
                      pasted.replace("http:", "https:"), pasted.replace("callback", "other"),
                      pasted.replace("localhost", "localhost@evil.invalid"), pasted + "#fragment",
                      pasted + "&state=wrong", pasted + "&%63ode=extra", pasted + "&error=denied",
                      pasted + "&access_token=token", pasted.replace("a%2Bb", "a+b"),
                      pasted.replace("state=", "other="), pasted.replace("code=", "other="),
                      pasted + "&x=%ZZ", pasted + "&x=%0d%0a", pasted + "x" * 32769):
            self.assertIsNone(browser._recovery_path(expected, wrong))

    def test_recovery_uses_numeric_loopback_once_and_never_follows_redirects(self):
        from unittest.mock import MagicMock, patch
        from urllib.parse import quote
        import time
        browser = self.browser
        for host in ("127.0.0.1", "[::1]", "localhost"):
            endpoint = f"http://{host}:5123/callback"
            expected = browser.recovery_request("https://auth.openai.com/oauth/authorize?state=abc123&redirect_uri="
                                                + quote(endpoint, safe=""))
            resource = browser._recovery_path(expected, endpoint + "?state=abc123&code=confirm")
            with patch("http.client.HTTPConnection") as connect:
                first, last = MagicMock(), MagicMock()
                if host == "localhost":
                    first.connect.side_effect = ConnectionRefusedError()
                    connect.side_effect = [first, last]
                else:
                    connect.return_value = last
                reply = last.getresponse.return_value.__enter__.return_value
                reply.status = 302
                reply.getheader.return_value = "https://example.invalid/"
                self.assertFalse(browser._send_local_return(expected, resource, time.monotonic() - 1))
                connect.assert_not_called()
                self.assertTrue(browser._send_local_return(expected, resource, time.monotonic() + 60))
                actual = [call.args[:2] for call in connect.call_args_list]
                wanted = ["127.0.0.1", "::1"] if host == "localhost" else [host.strip("[]")]
                self.assertEqual(actual, [(addr, 5123) for addr in wanted])
                first.request.assert_not_called()
                last.request.assert_called_once()
                self.assertEqual(last.request.call_args.args, ("GET", resource))
                self.assertEqual(last.request.call_args.kwargs["headers"]["Host"], host + ":5123")
                last.close.assert_called_once()

    def test_recovery_does_not_retry_when_delivery_uncertain(self):
        from unittest.mock import patch
        import time
        browser = self.browser
        expected = browser.recovery_request("https://auth.openai.com/oauth/authorize?state=attempt"
                                            "&redirect_uri=http%3A%2F%2Flocalhost%3A9123%2Fcallback")
        with patch("http.client.HTTPConnection") as connect:
            connect.return_value.getresponse.side_effect = TimeoutError()
            self.assertFalse(browser._send_local_return(expected, "/callback?code=test&state=attempt",
                                                       time.monotonic() + 60))
            connect.assert_called_once()
            connect.return_value.request.assert_called_once()
            connect.return_value.close.assert_called_once()


class CodingTools(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "Linux Home"
        self.home.mkdir()
        env = patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.home / "data"),
                         XDG_CONFIG_HOME=str(self.home / ".config"),
                         XDG_RUNTIME_DIR=str(self.home / "run"), LUMINUX_PIDS="private")
        env.start()
        self.addCleanup(env.stop)
        spec = importlib.util.spec_from_file_location("coding_tools", ASSETS / "coding_tools.py")
        self.tools = t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.commands = self.home / "run/coding-bin"
        self.folder = t.ROOT / "claude"
        self.assertTrue(t.ROOT.is_relative_to(self.home))
        self.messages = []
        t.manifest = Mock(side_effect=lambda key: self.info.copy())
        t.fetch = Mock(side_effect=self.response)
        self.release("1.9.0")

    def release(self, version, data=None, algorithm="sha512"):
        self.data = data if data is not None else archive(
            ("package/claude", elf() + version.encode()), ("package/sidecar", b"resource"))
        self.info = dict(version=version, url="https://registry.npmjs.org/fixture.tgz",
                         executable="package/claude", digest=hashlib.new(algorithm, self.data).hexdigest())

    def response(self, url):
        self.assertEqual(url, self.info["url"])
        body = io.BytesIO(self.data)
        body.headers = {"Content-Length": str(len(self.data))}
        return body

    def action(self, action, key="claude"):
        self.tools.operate(action, key, self.messages.append)

    def active(self):
        doc = self.tools.state("claude")
        return self.folder / doc["release"] / doc["exe"]

    def assert_idle(self):
        self.assertFalse(self.tools.status("claude")["busy"])
        self.assertFalse((self.folder / "progress").exists())
        self.assertEqual(list(self.folder.glob("stage-*")), [])

    def test_verified_install_and_update_without_replacing_running_files(self):
        t = self.tools
        self.action("install")
        first = self.active()
        self.assertEqual(first.read_bytes(), elf() + b"1.9.0")
        self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o700)
        self.assertEqual(first.with_name("sidecar").read_bytes(), b"resource")
        self.assertIn("100%", " ".join(self.messages))
        self.assertEqual(t.launcher("claude").read_text(), t.launcher_text("claude"))
        self.release("1.10.0", algorithm="sha256")
        self.action("check")
        self.assertEqual(t.status("claude")["latest"], "1.10.0")
        self.assertEqual(self.active(), first)
        t.fetch.assert_called_once()
        self.action("update")
        second = self.active()
        self.assertNotEqual(first, second)
        self.assertEqual(second.read_bytes(), elf() + b"1.10.0")
        self.assertTrue(first.exists())
        self.action("clean")
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assert_idle()

    def test_bad_checksum_wrong_cpu_and_low_space_preserve_installed_version(self):
        t = self.tools
        self.action("install")
        first = self.active()
        self.release("1.10.0")
        self.info["digest"] = "0" * 128
        with patch.object(t, "unpack", side_effect=AssertionError("unverified extraction")), self.assertRaises(t.Problem):
            self.action("update")
        self.release("1.10.0", archive(("package/claude", elf(62))))
        with self.assertRaises(t.Problem):
            self.action("update")
        self.release("1.10.0")
        with patch.object(t.shutil, "disk_usage", return_value=SimpleNamespace(free=0)), self.assertRaises(t.Problem):
            self.action("update")
        self.assertEqual(self.active(), first)
        self.assertTrue(first.exists())
        self.assertTrue(t.status("claude")["message"])
        self.assert_idle()
        self.action("update")
        self.assertNotEqual(self.active(), first)
        self.assertFalse(t.status("claude")["message"])

    def test_cancel_during_download_and_receipt_switch(self):
        t = self.tools
        self.action("install")
        first = self.active()
        self.release("2.0.0")

        def cancel(text):
            if "Downloading" in text:
                raise t.Cancelled()

        with self.assertRaises(t.Cancelled):
            t.operate("update", "claude", cancel)
        self.assert_idle()
        self.assertEqual(self.active(), first)
        with patch.object(t, "save", side_effect=t.Cancelled()), self.assertRaises(t.Cancelled):
            self.action("update")
        self.action("clean")
        self.assertEqual(self.active(), first)
        self.assertEqual(first.read_bytes(), elf() + b"1.9.0")
        self.assertEqual(len(list(self.folder.glob("release-*"))), 1)
        self.assert_idle()

    def test_cancel_first_install_recovers_orphaned_shortcut(self):
        t = self.tools
        with patch.object(t, "save", side_effect=t.Cancelled()), self.assertRaises(t.Cancelled):
            self.action("install")
        self.action("clean")
        self.assertFalse(t.status("claude")["version"])
        self.assertFalse(t.launcher("claude").exists())
        self.assertFalse((self.commands / "claude").exists())
        self.assert_idle()
        self.action("install")
        self.assertTrue(self.active().exists())

    def test_reject_downgrade_without_downloading(self):
        t = self.tools
        self.action("install")
        first = self.active()
        self.release("1.8.99")
        for action in ("check", "update", "install"):
            with self.assertRaises(t.Problem):
                self.action(action)
        t.fetch.assert_called_once()
        self.assertEqual(self.active(), first)

    def test_daily_update_once_per_day_and_independent_opt_out(self):
        t = self.tools
        with patch.object(t.time, "time", return_value=1_800_000_000) as clock:
            self.action("daily")
            t.manifest.assert_not_called()
            self.action("install")
            self.action("install", "codex")
            self.action("auto-off")
            self.release("2.0.0")
            t.manifest.reset_mock()
            clock.return_value += 86399
            self.action("daily", "codex")
            t.manifest.assert_not_called()
            clock.return_value += 1
            self.action("daily")
            self.action("daily", "codex")
            self.action("daily", "codex")
            t.manifest.assert_called_once_with("codex")
            self.assertEqual(t.state("codex")["version"], "2.0.0")
            self.assertEqual(t.state("claude")["version"], "1.9.0")
            self.action("update")  # An explicit update should preserve the opt-out.
            self.assertFalse(t.status("claude")["automatic"])
            self.action("auto-on")
            self.assertTrue(t.status("claude")["automatic"])

    def test_wrapper_and_uninstall_leave_user_files_and_other_tools_alone(self):
        t = self.tools
        personal = self.home / ".local/bin/claude"
        personal.parent.mkdir(parents=True)
        personal.write_text("my command")
        config = self.home / ".claude.json"
        config.write_text("my settings")
        self.action("install")
        self.action("install", "codex")
        wrapper = self.commands / "claude"
        self.assertTrue(os.access(wrapper, os.X_OK))
        self.assertIn('run claude "$@"', wrapper.read_text())
        self.action("remove")
        self.action("clean")
        self.assertFalse(wrapper.exists())
        self.assertFalse(t.launcher("claude").exists())
        self.assertFalse(t.status("claude")["version"])
        self.assertEqual(personal.read_text(), "my command")
        self.assertEqual(config.read_text(), "my settings")
        self.assertTrue((self.commands / "codex").exists())
        self.assertTrue(t.launcher("codex").exists())

    def test_bad_receipt_does_not_break_other_tools(self):
        t = self.tools
        bad = t.directory(t.ROOT / "codex") / "state.json"
        bad.write_text("{")
        self.action("install")
        self.assertTrue(self.active().exists())
        self.assertTrue((self.commands / "claude").exists())
        self.assertEqual(bad.read_text(), "{")
        self.assertTrue(t.status("codex")["message"])
        self.assertFalse((self.commands / "codex").exists())

    def test_legacy_hammer_is_replaced_only_for_unmodified_launchers(self):
        t = self.tools
        self.action("install")
        entry = t.launcher("claude")
        old = t.launcher_text("claude", legacy=True)
        self.assertIn("Icon=applications-development\n", old)
        entry.write_text(old)
        self.action("clean")
        self.assertEqual(entry.read_text(), t.launcher_text("claude"))
        self.assertIn("Icon=" + str(t.icon_path("claude")) + "\n", entry.read_text())
        edited = old.replace("Name=Claude Code", "Name=My agent")
        entry.write_text(edited)
        with self.assertRaises(t.Problem):
            self.action("clean")
        self.assertEqual(entry.read_text(), edited)
        self.assertEqual(len({t.icon_path(k) for k in t.TOOLS}), 12)
        for key in t.TOOLS:
            self.assertTrue(t.icon_path(key).is_file())
            self.assertNotIn("applications-development", t.launcher_text(key))

    def test_t3_web_supplies_the_shared_command(self):
        t = self.tools
        t.directory(t.ROOT / "t3-web")
        t.save("t3-web", dict(version="0.1.18", release="release-" + "1" * 32, exe="t3"))
        t.wrappers()
        self.assertIn('run t3 "$@"', (self.commands / "t3").read_text())
        self.assertFalse((self.commands / "t3-web").exists())
        t.save("t3-web", {})
        t.wrappers()
        self.assertFalse((self.commands / "t3").exists())

    def test_t3_cli_default_graphical_start_and_custom_arguments(self):
        import coding_t3
        t = self.tools
        program = self.home / "t3"
        with patch.object(os, "geteuid", return_value=1000), patch.object(t, "executable", return_value=program), \
                patch.object(t, "available_tool", return_value=True) as installed, \
                patch.object(coding_t3, "launch") as launch, patch.object(t.os, "execvpe") as execute:
            for display in ("WAYLAND_DISPLAY", "DISPLAY"):
                with patch.dict(os.environ, {"WAYLAND_DISPLAY": "", "DISPLAY": "", display: "test"}):
                    for args in ([], ["start"]):
                        self.assertEqual(t.main(["run", "t3", *args]), 0)
                        self.assertEqual(launch.call_args.args[:2], ("t3-web", program))
                        launch.reset_mock()
                        execute.assert_not_called()
                    for args in (["--help"], ["--no-browser"], ["start", "--no-browser"],
                                 ["start", "--port", "3774"], ["--version"]):
                        t.main(["run", "t3", *args])
                        self.assertEqual(execute.call_args.args[:2], (str(program), [str(program), *args]))
                        execute.reset_mock()
                    launch.assert_not_called()
            with patch.dict(os.environ, WAYLAND_DISPLAY="", DISPLAY=""):
                for args in ([], ["start"]):
                    t.main(["run", "t3", *args])
                    self.assertEqual(execute.call_args.args[:2], (str(program), [str(program), *args]))
                launch.assert_not_called()
            installed.return_value = False
            with patch.dict(os.environ, WAYLAND_DISPLAY="test"):
                self.assertEqual(t.main(["run", "t3"]), 0)
                self.assertEqual(launch.call_args.args[:2], ("t3", program))

    def test_cleanup_only_collects_staging_and_marked_release_directories(self):
        t = self.tools
        self.action("install")
        stage = self.folder / "stage-abcdefgh"
        unknown = self.folder / ("release-" + "0" * 32)
        foreign = self.folder / ("release-" + "a" * 32)
        for folder in (stage, unknown, foreign):
            folder.mkdir()
        (foreign / ".luminux-managed").write_text("codex")
        linked = self.folder / "stage-12345678"
        linked.symlink_to(self.home, target_is_directory=True)
        self.action("clean")
        self.assertFalse(stage.exists())
        self.assertTrue(unknown.exists() and foreign.exists() and linked.is_symlink())
        self.assertTrue(self.active().exists())

    def test_lock_and_progress_visible_to_store(self):
        t = self.tools
        t.directory(self.folder)
        with t.locked(self.folder):
            (self.folder / "progress").write_text("Downloading 10%")
            state = t.status("claude")
            self.assertTrue(state["busy"])
            self.assertEqual(state["progress"], "Downloading 10%")
            with self.assertRaises(BlockingIOError):
                self.action("install")
            t.manifest.assert_not_called()

    def test_archive_paths_links_and_expanded_size(self):
        t = self.tools
        for bad in (("../outside", b"x"), (str(self.home / "outside"), b"x"),
                    ("link", tarfile.SYMTYPE), ("link", tarfile.LNKTYPE), ("pipe", tarfile.FIFOTYPE)):
            with self.subTest(bad=bad):
                self.release("2.0.0", archive(("package/claude", elf()), bad))
                with self.assertRaises(t.Problem):
                    self.action("install")
                self.assertFalse((self.home / "outside").exists())
                self.assertFalse(t.status("claude")["version"])
                self.assert_idle()
        self.release("2.0.0")
        with patch.object(t, "MAX_EXPANDED", 64), self.assertRaises(t.Problem):
            self.action("install")
        self.assert_idle()

    def test_untrusted_downloads_and_size_mismatch(self):
        t = self.tools
        for url in ("http://registry.npmjs.org", "https://github.com.attacker.invalid/",
                    "https://github.com@127.0.0.1/", "file:///tmp/local", "https://localhost/"):
            with self.assertRaises(t.Problem):
                t.safe_url(url)
        t.safe_url("https://release-assets.githubusercontent.com/path")
        request = t.urllib.request.Request(self.info["url"])
        with self.assertRaises(t.Problem):
            t.Redirects().redirect_request(request, None, 302, "", {}, "https://127.0.0.1/")
        self.info["size"] = len(self.data) + 1
        with self.assertRaises(t.Problem):
            self.action("install")
        self.assert_idle()

    def test_denied_execution_and_receipt_path_escape(self):
        t = self.tools
        with patch.object(t.os, "access", return_value=False), self.assertRaises(t.Problem):
            self.action("install")
        self.assertFalse(t.status("claude")["version"])
        self.assert_idle()
        for release, exe in (("../foreign", "cli"), ("release-" + "0" * 32, "../cli"),
                             ("release-" + "f" * 32, "/foreign")):
            t.save("claude", dict(release=release, exe=exe, version="1.0.0"))
            with self.assertRaises(t.Problem):
                t.state("claude")
            self.assertFalse(t.status("claude")["version"])

    def test_runtime_selection_does_not_invoke_privileged_commands(self):
        t = self.tools
        with patch.object(t.subprocess, "Popen", side_effect=AssertionError("unexpected launch")):
            for pids, expected in (("private", False), ("shared", False), ("", True)):
                with patch.dict(os.environ, LUMINUX_PIDS=pids):
                    self.assertEqual(t.is_proot(), expected)
            with patch.dict(os.environ, LUMINUX_PIDS=""):
                self.action("install")
                self.assertTrue(self.active().exists())

    def test_web_shortcuts_are_managed_separately_from_packages(self):
        t = self.tools
        with patch.object(os, "geteuid", return_value=1000), patch.object(t, "open_web") as launch:
            for key in t.WEB_APPS:
                entry = t.launcher(key)
                with self.assertRaises(t.Problem):
                    t.main(["open", key])
                self.action("install", key)
                self.assertFalse(t.status(key)["automatic"])
                self.assertIn("Exec=/tmp/coding_tools.py open " + key, entry.read_text())
                self.assertEqual(t.main(["open", key]), 0)
                launch.assert_called_with(key)
                for action in ("daily", "clean"):
                    self.assertEqual(t.batch(action), 0)
                self.assertEqual(t.status(key)["version"], "web")
                self.action("remove", key)
                self.assertFalse(entry.exists())
                entry.write_text("custom shortcut")
                self.assertFalse(t.status(key)["version"])
                with self.assertRaises(t.Problem):
                    self.action("install", key)
                self.action("remove", key)
                self.assertEqual(entry.read_text(), "custom shortcut")
        t.manifest.assert_not_called()
        t.fetch.assert_not_called()

    def test_web_targets_are_fixed_and_request_no_guest_payload(self):
        t = self.tools
        with patch.object(os, "geteuid", return_value=1000), patch.object(t.subprocess, "Popen") as launch:
            for args in (["web", "codex"], ["web", "chatgpt", "other"], ["web", "../claude"],
                         ["web", "https://example.org"], ["console", "gemini"], ["run", "grok"],
                         ["check", "deepseek"], ["update", "perplexity"]):
                self.assertEqual(t.main(args), 64)
            with patch.object(t, "browser_ready", return_value=False):
                for key in t.CHAT_URLS:
                    with self.assertRaisesRegex(t.Problem, "Cutefish browser"):
                        t.main(["web", key])
                launch.assert_not_called()
            with patch.object(t.os, "access", side_effect=lambda path, mode: path == "/tmp/luminux-browser"):
                for pids in ("private", "shared", ""):
                    with patch.dict(os.environ, LUMINUX_PIDS=pids, LUMINUX_BROWSER_NS="unavailable"):
                        for key in t.CHAT_URLS:
                            self.assertEqual(t.main(["web", key]), 0)
                            self.assertEqual(launch.call_args.args[0][1:], ["/tmp/luminux-browser", "--ai", key])
        t.manifest.assert_not_called()

    def test_login_handlers_are_scoped_to_providers(self):
        t = self.tools
        t.wrappers()
        self.assertFalse((self.commands / "xdg-open").exists())
        original = dict(XDG_CURRENT_DESKTOP="Cutefish", BROWSER="old-browser",
                        PATH="/usr/bin:/bin", XDG_CONFIG_DIRS="/etc/xdg", XDG_DATA_DIRS="/usr/share")
        with patch.dict(os.environ, original):
            for key in (*t.DESKTOPS, *t.AGENTS, *t.T3):
                env = t.environment(key)
                self.assertEqual(env["BROWSER"], str(t.browser_dir() / "xdg-open"))
                self.assertEqual(shutil.which("xdg-open", path=env["PATH"]), env["BROWSER"])
                self.assertEqual(env["XDG_CURRENT_DESKTOP"], "LuminuxAI:Cutefish")
                self.assertEqual(os.environ["BROWSER"], "old-browser")
            # A managed T3 session can start the same wrapper a second time.
            with patch.dict(os.environ, env):
                self.assertEqual(t.environment("opencode-desktop")["PATH"], env["PATH"])
        with patch.dict(os.environ, env), patch.object(t.os, "geteuid", return_value=1000), \
                patch.object(t.os, "execve") as execute:
            for target in ("https://example.invalid/oauth?state=a%2Fb%3D&redirect_uri=http%3A%2F%2Flocalhost#next",
                           "http://localhost/callback?code=a+b", "http://[::1]:1234/", "http://127.0.0.1:3773/",
                           "https://example.invalid/?data=$(uname)&a='x'", "http://remote.invalid/"):
                t.main(["xdg-open", target])
                program, argv, child = execute.call_args.args
                self.assertEqual(program, "/tmp/luminux-browser")
                self.assertEqual(argv, [program, "--login", target])
                self.assertNotIn("BROWSER", child)
                for name in original.keys() - {"BROWSER"}:
                    self.assertEqual(child[name], original[name])
            for target in ("/home/luminux/My Project", "file:///home/luminux", "mailto:test@example.invalid"):
                t.main(["xdg-open", "--", target])
                program, argv, child = execute.call_args.args
                self.assertEqual(program, "/usr/bin/xdg-open")
                self.assertEqual(argv, [program, target])
                self.assertNotIn("BROWSER", child)
                self.assertEqual(child["PATH"], original["PATH"])
            execute.reset_mock()
            for args in ([], [""], ["--no-sandbox"], ["--", "--ai"], [" https://example.invalid"],
                         ["javascript:void(0)"], ["//example.invalid"], ["https ://example.invalid"],
                         ["https://example.invalid", "--no-sandbox"], ["http://localhost/\n--other"]):
                self.assertEqual(t.main(["xdg-open", *args]), 64)
            execute.assert_not_called()

    def test_browser_setup_preserves_unrelated_files_and_symlinks(self):
        t = self.tools
        config = Path(os.environ["XDG_CONFIG_HOME"])
        config.mkdir()
        override = config / "luminuxai-mimeapps.list"
        prefs = config / "mimeapps.list"
        prefs.write_text("custom desktop preferences")
        override.write_text("custom provider preferences")
        t.prepare_browser()
        self.assertEqual(override.read_text(), "custom provider preferences")
        override.unlink()
        override.symlink_to(prefs)
        t.prepare_browser()
        self.assertTrue(override.is_symlink())
        self.assertEqual(prefs.read_text(), "custom desktop preferences")
        override.unlink()
        alias = self.home / "config-link"
        alias.symlink_to(config)
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(alias)):
            t.prepare_browser()
        self.assertFalse(override.exists())

    def test_guest_xdg_and_gio_resolve_private_handler(self):
        for selected in (False, True):
            with self.subTest(selected=selected):
                self.check_guest_openers(selected)

    def check_guest_openers(self, selected):
        # Exercise the actual guest utilities without a display, network or
        # browser. Replace only the two /tmp entry points with an argv recorder.
        t = self.tools
        root = self.home.parent / ("selected" if selected else "ask")
        root.mkdir()
        capture = root / "capture"
        capture.write_text("#!/usr/bin/python3\nimport os, sys\nfrom pathlib import Path\n"
                           "Path(os.environ['RECORD']).write_bytes(b'\\0'.join(map(os.fsencode, sys.argv[1:])))\n")
        capture.chmod(0o700)
        prefs = root / "config/mimeapps.list"
        prefs.parent.mkdir()
        desktop = root / "data/applications/fixture-browser.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.write_text("[Desktop Entry]\nType=Application\nName=Fixture browser\n"
                           f"Exec={capture} --pinned-default %u\n"
                           "MimeType=x-scheme-handler/http;x-scheme-handler/https;\n")
        handlers = "".join(f"x-scheme-handler/{scheme}={desktop.name};\n" for scheme in ("http", "https"))
        desktop.with_name("mimeinfo.cache").write_text("[MIME Cache]\n" + handlers)
        original = "[Default Applications]\n" + (handlers if selected else "")
        prefs.write_text(original)
        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(root / "runtime"), XDG_CURRENT_DESKTOP="Cutefish",
                        XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_HOME=str(root / "data"),
                        XDG_CONFIG_DIRS="/etc/xdg", XDG_DATA_DIRS="/usr/share", WAYLAND_DISPLAY="fixture"):
            t.wrappers()
            regular = os.environ.copy()
            env = t.environment("opencode-desktop")
            opener = Path(env["BROWSER"])
            entry = t.browser_dir() / "applications/luminux-ai-browser.desktop"
            opener.write_text(opener.read_text().replace("/tmp/coding_tools.py", str(capture)))
            entry.write_text(entry.read_text().replace("/tmp/luminux-browser", str(capture)))
        self.assertEqual(prefs.read_text(), original)
        self.assertEqual(env["XDG_CONFIG_HOME"], regular["XDG_CONFIG_HOME"])
        for scheme in ("http", "https"):
            query = ["/usr/bin/gio", "mime", "x-scheme-handler/" + scheme]
            if selected:
                before = subprocess.check_output(query, env=regular, text=True, timeout=8)
                self.assertIn(desktop.name, before.splitlines()[0])
            mime = subprocess.check_output(query, env=env, text=True, timeout=8)
            self.assertIn(entry.name, mime.splitlines()[0])
        url = "https://example.invalid/oauth?state=a%2Fb&prompt=consent#next"
        for i, command in enumerate(([str(opener)], ["xdg-open"], ["/usr/bin/xdg-open"], ["/usr/bin/gio", "open"])):
            record = root / str(i)
            subprocess.run([*command, url], env=dict(env, RECORD=str(record)), check=True, timeout=8,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(100):
                if record.exists() and record.stat().st_size:
                    break
                time.sleep(0.02)
            self.assertIn(record.read_bytes(), [prefix + url.encode() for prefix in (b"xdg-open\0", b"--login\0")])

    def test_cli_rejects_root_unknown_tools_and_open_arguments(self):
        t = self.tools
        with patch.object(t.os, "geteuid", return_value=0), self.assertRaises(t.Problem):
            t.main(["install", "claude"])
        with patch.object(t.os, "geteuid", return_value=1000):
            for args in (["install", "../other"], ["open", "codex", "--extra"], ["desktop", "claude"],
                         ["terminal", "t3"], ["bad", "t3"]):
                self.assertEqual(t.main(args), 64)
            with self.assertRaises(t.Problem):
                t.main(["open", "codex"])
        t.manifest.assert_not_called()

    def test_open_dispatches_to_cutefish_terminal_or_desktop(self):
        t = self.tools
        self.action("install")
        with patch.object(t.os, "geteuid", return_value=1000), patch("builtins.print"), \
                patch.object(t.subprocess, "Popen") as spawn:
            with patch.object(t.os, "access", return_value=False), self.assertRaises(t.Problem):
                t.main(["open", "claude"])
            spawn.assert_not_called()
            with patch.object(t.os, "access", return_value=True):
                self.assertEqual(t.main(["open", "claude"]), 0)
            args, kwargs = spawn.call_args
            self.assertEqual(Path(args[0][0]).name, "cutefish-terminal")
            self.assertEqual(args[0][1:], ["-e", "/usr/bin/python3", t.SCRIPT, "terminal", "claude"])
            self.assertTrue(kwargs["start_new_session"])
            self.assertEqual(kwargs["cwd"], self.home)
            self.assertFalse(kwargs.get("shell", False))
            with patch.object(t, "executable", return_value=Path("/fake/t3")):
                for key in t.T3:
                    self.assertEqual(t.main(["open", key]), 0)
                    self.assertEqual(spawn.call_args.args[0], [sys.executable, t.SCRIPT, "desktop", key])

    def test_desktop_preference_and_explicit_terminal(self):
        t = self.tools
        with patch.object(t.os, "geteuid", return_value=1000), patch("builtins.print"), \
                patch.object(t.os, "access", return_value=True), patch.object(t, "executable"), \
                patch.object(t.subprocess, "Popen") as spawn:
            for cli, gui in t.COMPANIONS.items():
                cases = [({gui, "t3"}, gui if cli == "opencode" else "t3")] if cli != "freebuff" else []
                if cli != "freebuff":
                    cases.extend([({"t3"}, "t3"), ({"t3-web"}, "t3-web")])
                for installed, expected in cases:
                    with patch.object(t, "available_tool", side_effect=installed.__contains__):
                        self.assertEqual(t.main(["open", cli]), 0)
                        self.assertEqual(spawn.call_args.args[0], [sys.executable, t.SCRIPT, "desktop", expected])
                        self.assertEqual(t.main(["console", cli]), 0)
                        self.assertEqual(spawn.call_args.args[0][-2:], ["terminal", cli])
                self.assertEqual(t.main(["console", gui]), 64)
            with patch.object(t, "available_tool", side_effect={"t3", "t3-web"}.__contains__):
                self.assertEqual(t.main(["open", "freebuff"]), 0)
                self.assertEqual(spawn.call_args.args[0][-2:], ["terminal", "freebuff"])
            self.assertEqual(t.main(["open", "codex"]), 0)
            self.assertEqual(spawn.call_args.args[0][-2:], ["desktop", "codex"])
            self.assertEqual(t.main(["console", "codex"]), 0)
            self.assertEqual(spawn.call_args.args[0][-2:], ["terminal", "codex"])
            self.assertEqual(t.main(["console", "t3-web"]), 64)

    def test_only_explicit_compatibility_can_start_a_guest(self):
        t = self.tools
        vm = SimpleNamespace(installed=Mock(return_value=True), launch=Mock(return_value=True))
        with patch.dict(os.environ, LUMINUX_KVM="1", LUMINUX_PIDS="shared"), \
                patch.dict(sys.modules, kvm_session=vm), patch.object(t, "executable"), \
                patch.object(t, "available_tool", return_value=True), patch.object(t.os, "access", return_value=True), \
                patch.object(t.os, "geteuid", return_value=1000), patch.object(t.subprocess, "Popen") as spawn:
            for name in t.CHAT_URLS:
                self.assertEqual(t.main(["open", name]), 0)
                self.assertEqual(spawn.call_args.args[0][1:], ["/tmp/luminux-browser", "--ai", name])
            for name in ("t3", "t3-web", "opencode-desktop", "codex"):
                t.open_tool(name)
                self.assertEqual(spawn.call_args.args[0][-2:], ["desktop", "t3-web" if name in t.T3 else name])
            t.open_tool("codex", terminal=True)
            self.assertEqual(spawn.call_args.args[0][-2:], ["terminal", "codex"])
            self.assertEqual(t.main(["native", "chatgpt"]), 0)
            self.assertEqual(spawn.call_args.args[0][-2:], ["desktop", "chatgpt"])
            vm.launch.assert_not_called()
            vm.installed.assert_not_called()
            spawn.reset_mock()
            for name in (*t.ELECTRON, "codex"):
                self.assertEqual(t.main(["compatible", name]), 0)
                vm.launch.assert_called_once_with("", "codex-gui" if name == "codex" else name)
                vm.launch.reset_mock()
            for name in ("t3", "t3-web", "gemini", "opencode-desktop"):
                self.assertEqual(t.main(["compatible", name]), 64)
            vm.installed.return_value = False
            with self.assertRaises(t.Problem):
                t.main(["compatible", "codex"])
            vm.launch.assert_not_called()
            spawn.assert_not_called()

    def test_new_and_migrated_shortcuts_are_independent_of_desktop_packages(self):
        t = self.tools
        for key in t.ELECTRON:
            self.action("shortcut", key)
            entry = t.launcher(key)
            self.assertTrue(t.status(key)["shortcut"])
            self.assertIn(f"StartupWMClass=luminux-coding-{key}", entry.read_text())
            self.assertNotIn("version", t.state(key))
            self.action("clean", key)
            self.assertTrue(entry.exists())
            self.action("unshortcut", key)
            self.assertFalse(entry.exists())
            package = dict(version="1.0.0", release="release-" + "1"*32, exe="legacy")
            t.save(key, package)
            entry.write_text(t.launcher_text(key, previous=True))
            self.action("clean", key)
            self.assertEqual(entry.read_text(), t.launcher_text(key))
            self.action("unshortcut", key)
            self.action("clean", key)
            self.assertFalse(entry.exists())
            self.assertEqual(t.status(key)["version"], "1.0.0")
            self.action("shortcut", key)
            self.action("remove", key)
            self.assertFalse(t.status(key)["version"])
            self.assertTrue(t.status(key)["shortcut"])
            self.action("unshortcut", key)
            entry.write_text("custom")
            with self.assertRaises(t.Problem):
                self.action("shortcut", key)
            self.assertEqual(entry.read_text(), "custom")
        t.manifest.assert_not_called()
        t.fetch.assert_not_called()

    def test_t3_editions_share_one_window_launcher_and_preserve_custom_entries(self):
        t = self.tools
        old = t.directory(t.APPS) / "luminux-coding-t3-web.desktop"
        old.write_text(t.launcher_text("t3-web", previous=True))
        t.directory(t.ROOT / "t3-web")
        package = dict(version="1.0.0", release="release-" + "1"*32, exe="server")
        t.save("t3-web", package)
        self.assertEqual(t.batch("clean"), 0)
        entry = t.launcher("t3")
        self.assertFalse(old.exists())
        self.assertEqual(entry, t.launcher("t3-web"))
        self.assertIn("StartupWMClass=luminux-coding-t3\n", entry.read_text())
        self.assertIn("Exec=/tmp/coding_tools.py open t3\n", entry.read_text())
        old.write_text("custom")
        t.directory(t.ROOT / "t3")
        t.save("t3", package)
        self.assertEqual(t.preferred("t3"), "t3-web")
        self.action("remove", "t3-web")
        self.assertTrue(entry.exists())
        self.assertEqual(t.preferred("t3"), "t3")
        self.action("remove", "t3")
        self.assertFalse(entry.exists())
        self.assertEqual(old.read_text(), "custom")

    def test_managed_agents_only_on_command_path(self):
        t = self.tools
        with patch.object(t, "available_tool", return_value=True):
            t.wrappers()
        self.assertEqual({p.name for p in self.commands.iterdir()}, {*t.AGENTS, "t3"})
        self.assertIn('run agy "$@"', (self.commands / "agy").read_text())
        with patch.dict(os.environ, ELECTRON_DISABLE_SANDBOX="1", CHROME_DEVEL_SANDBOX="not-a-helper"):
            for key in (*t.T3, *t.DESKTOPS):
                for var in ("ELECTRON_DISABLE_SANDBOX", "CHROME_DEVEL_SANDBOX"):
                    self.assertNotIn(var, t.environment(key))

    def test_noninteractive_commands_preserve_arguments_and_exit_directly(self):
        t = self.tools
        self.action("install")
        args = ["--version", "a b", "$(unchanged)", "", "--", "-e"]
        dirty = dict(LD_PRELOAD="external", LD_LIBRARY_PATH="other", NODE_OPTIONS="-r extension",
                     ELECTRON_RUN_AS_NODE="1")
        with patch.object(t.os, "geteuid", return_value=1000), patch.dict(os.environ, dirty), \
                patch.object(t.os, "execvpe") as execute, \
                patch.object(t.subprocess, "run", side_effect=AssertionError("unexpected diagnostic")):
            t.main(["run", "claude", *args])
            program, actual, env = execute.call_args.args
            self.assertEqual(program, str(self.active()))
            self.assertEqual(actual, [program, *args])
            self.assertTrue(set(dirty).isdisjoint(env))
            self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")
            self.assertEqual(t.environment("opencode")["OPENCODE_DISABLE_AUTOUPDATE"], "1")
            self.assertEqual(t.environment("t3")["OPENCODE_DISABLE_AUTOUPDATE"], "1")
            self.assertEqual(t.environment("t3-web")["DISABLE_AUTOUPDATER"], "1")

    def test_codex_probe_is_sandboxed_and_never_retried_unrestricted(self):
        t = self.tools
        cli = Path("/fake/codex")
        with patch.object(t.os, "geteuid", return_value=1000), patch.object(t, "executable", return_value=cli), \
                patch.object(t.sys, "stdin", SimpleNamespace(isatty=lambda: False)), patch.dict(os.environ, LUMINUX_PIDS=""):
            for result in (0, 1, t.subprocess.TimeoutExpired("sensitive-command", 12)):
                with self.subTest(result=result), patch("builtins.print") as notify, \
                        patch.object(t.subprocess, "Popen") as probe, patch.object(t.os, "killpg") as kill, \
                        patch.object(t.subprocess, "call", return_value=0) as run:
                    child = probe.return_value.__enter__.return_value
                    child.wait.side_effect = [result]
                    self.assertEqual(t.main(["terminal", "codex"]), 0)
                    probe.assert_called_once()
                    self.assertEqual(probe.call_args.args[0], [str(cli), "sandbox", "--", "/bin/pwd"])
                    self.assertEqual(probe.call_args.kwargs["stderr"], t.subprocess.DEVNULL)
                    self.assertTrue(probe.call_args.kwargs["start_new_session"])
                    self.assertGreater(child.wait.call_args.kwargs["timeout"], 0)
                    if isinstance(result, Exception):
                        kill.assert_called_once_with(child.pid, t.signal.SIGKILL)
                    else:
                        kill.assert_not_called()
                    run.assert_called_once()
                    self.assertEqual(run.call_args.args[0][0], str(cli))
                    self.assertNotIn("/bin/pwd", run.call_args.args[0])
                    self.assertNotIn("danger-full-access", repr(run.call_args.args))
                    if result:
                        self.assertIn("sandbox", repr(notify.call_args_list))
                        self.assertNotIn("sensitive-command", repr(notify.call_args_list))
                    else:
                        notify.assert_not_called()

    def test_preserve_custom_launcher_and_redact_network_errors(self):
        t = self.tools
        t.directory(t.APPS)
        entry = t.launcher("claude")
        entry.write_text("my custom launcher")
        with self.assertRaises(t.Problem):
            self.action("install")
        self.action("clean")
        self.assertEqual(entry.read_text(), "my custom launcher")
        t.manifest.side_effect = TimeoutError("sensitive-details")
        with self.assertRaises(TimeoutError):
            self.action("install")
        message = t.status("claude")["message"]
        self.assertTrue(message)
        self.assertNotIn("sensitive-details", message)


if __name__ == "__main__":
    unittest.main()
