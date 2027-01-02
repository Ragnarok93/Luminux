#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline failure-path tests. Real Cockos installations run in the desktop matrix."""
import configparser
import fcntl
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
ELF = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0"
PREFIX = "reaper_linux_aarch64/REAPER/"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ASSETS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def page(version, digest):
    return (f'<a>REAPER v4.75</a><div>REAPER v{version} - 14MB</div>'
            f'<div>sha256sum reaper{version.replace(".", "")}_linux_x86_64.tar.xz<br>{"f"*64}</div>'
            f'<div>sha256sum reaper{version.replace(".", "")}_linux_aarch64.tar.xz<br>{digest}</div>').encode()


def archive(version, extra=None, binary=ELF):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz") as tar:
        for filename, content in (("reaper", binary + version.encode()), ("libSwell.so", ELF)):
            member = tarfile.TarInfo(PREFIX + filename)
            member.mode = 0o755
            member.size = len(content)
            tar.addfile(member, io.BytesIO(content))
        if extra:
            tar.addfile(extra)
    return data.getvalue()


def setup_archive(extra=None):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as package:
        for filename in ("install.py", extra):
            if filename:
                entry = zipfile.ZipInfo("reapertino-v1.0.7/" + filename)
                entry.external_attr = 0o100644 << 16
                package.writestr(entry, b"# setup fixture")
    return data.getvalue()


class Reaper(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = mock.patch.dict(os.environ, HOME=temp.name, XDG_DATA_HOME=temp.name,
                              XDG_CONFIG_HOME=str(self.home / ".config"), LUMINUX_CATALOG_INSTALL="1")
        env.start()
        self.addCleanup(env.stop)
        account = mock.patch("os.geteuid", return_value=1000)
        account.start()
        self.addCleanup(account.stop)
        self.manager = m = load("reaper_store")
        self.requests = []
        self.theme = setup_archive()
        m.THEME_SHA = hashlib.sha256(self.theme).hexdigest()
        setup = mock.patch.object(m, "run_setup", side_effect=self.simulate_setup)
        self.setup = setup.start()
        self.addCleanup(setup.stop)
        self.publish("7.87")

        def fetch(url, timeout):
            self.requests.append(url)
            if url == m.HASH_PAGE:
                data = self.html
            elif url == m.THEME_URL:
                data = self.theme
            else:
                self.assertEqual(url, self.url)
                data = self.package
            stream = io.BytesIO(data)
            stream.status = 200
            return stream

        opener = mock.patch.object(m.urllib.request, "build_opener", return_value=mock.Mock(open=fetch))
        opener.start()
        self.addCleanup(opener.stop)

    def simulate_setup(self, source, profile, restore=False):
        # Exercise the Store transaction without executing downloaded code.
        # The real upstream setup runs in the two ARM64 desktop sessions.
        m = self.manager
        self.assertEqual((source / "install.py").read_bytes(), b"# setup fixture")
        prefs = profile / "reaper.ini"
        theme = profile / m.THEME.relative_to(m.PROFILE)
        if restore:
            prefs.write_bytes(self.original)
            theme.unlink()
        else:
            self.original = prefs.read_bytes()
            theme.parent.mkdir(parents=True, exist_ok=True)
            theme.write_bytes(b"full theme")
            with prefs.open("a") as stream:
                stream.write(f"transport_dock_pos=3\nlastthemefn5={m.THEME}\n")

    def publish(self, version, **kwargs):
        self.package = archive(version, **kwargs)
        self.html = page(version, hashlib.sha256(self.package).hexdigest())
        self.url = f"https://www.reaper.fm/files/{version.split('.')[0]}.x/reaper{version.replace('.', '')}_linux_aarch64.tar.xz"

    def test_metadata_and_download_policy(self):
        m = self.manager
        self.assertEqual(m.release(page(m.MINIMUM, m.MINIMUM_SHA))[:2], (m.MINIMUM, m.MINIMUM_SHA))
        self.assertGreater(m.number("7.90"), m.number("7.899"))
        for invalid in (page("7.86", "1" * 64), page("7.59", "1" * 64),
                        self.html.replace(b"aarch64", b"i686"), self.html + page("7.87", "0" * 64),
                        self.html + page("7.88", "1" * 64), self.html.replace(b"7.87", b"7.87rc1")):
            with self.assertRaises(m.Error):
                m.release(invalid)
        for url in ("http://reaper.fm/", "https://www.reaper.fm.attacker.test/", "https://bad.test@reaper.fm/"):
            with self.assertRaises(m.Error):
                m.Redirect().redirect_request(None, None, 302, "", {}, url)
        with self.assertRaises(m.Error):
            m.fetch(m.HASH_PAGE, io.BytesIO(), 1)

    def test_install_schedule_update_remove_reinstall(self):
        m = self.manager
        prefs = self.home / ".config/REAPER/reaper.ini"
        prefs.parent.mkdir(parents=True)
        prefs.write_text("[reaper]\nmy_prefs=1\n")
        m.manage("schedule")
        self.assertFalse(self.requests)
        m.manage("install")
        self.assertEqual(m.DESKTOP.read_bytes(), m.ENTRY)
        self.assertEqual(m.status()["installed_version"], "7.87")
        self.assertEqual(self.requests, [m.HASH_PAGE, self.url])
        m.manage("schedule")
        self.assertEqual(len(self.requests), 2)
        m.manage("install")
        self.assertEqual(self.requests.count(self.url), 1)
        self.publish("7.871")
        m.manage("check")
        self.assertEqual(m.status()["latest_version"], "7.871")
        self.assertEqual(m.status()["installed_version"], "7.87")
        m.manage("auto-off")
        m.manage("schedule")
        self.assertNotIn(self.url, self.requests)
        m.manage("auto-on")
        m.manage("schedule")
        self.assertEqual(m.status()["installed_version"], "7.871")
        self.assertEqual(len(list(m.ROOT.glob("release-*"))), 1)
        m.manage("remove")
        self.assertFalse(m.DESKTOP.exists())
        self.assertFalse(m.CURRENT.is_symlink())
        m.manage("install")
        self.assertEqual(prefs.read_text(), "[reaper]\nmy_prefs=1\n")
        self.setup.assert_not_called()
        self.assertNotIn(m.THEME_URL, self.requests)

    def test_theme_integrity_and_redirect_isolation(self):
        m = self.manager
        upstream = load("reaper_store")  # unmodified release pin, independent of fixture
        self.assertEqual(upstream.THEME_URL,
                         "https://github.com/mtunix/reapertino/releases/download/v1.0.7/reapertino-v1.0.7.zip")
        self.assertEqual(upstream.THEME_SHA, "a5cddf58881712ce6f3a34528432c9fce1e76f4e3da3d39441142abdff1318cf")
        for handler, url in ((m.ThemeRedirect, "https://github.com.invalid/look"),
                             (m.ThemeRedirect, "http://release-assets.githubusercontent.com/look"),
                             (m.ThemeRedirect, "https://www.reaper.fm/look"),
                             (m.Redirect, m.THEME_URL)):
            with self.assertRaises(m.Error):
                handler().redirect_request(None, None, 302, "", {}, url)
        self.theme += b"bad"
        with self.assertRaisesRegex(m.Error, "ReaPertino"):
            m.manage("install")
        self.setup.assert_not_called()
        self.assertFalse(m.CURRENT.is_symlink())
        self.assertFalse(m.THEME.exists())
        self.assertFalse(m.DESKTOP.exists())
        self.assertFalse((m.PROFILE / "reaper.ini").exists())

    def test_invalid_layout_archive_never_reaches_setup(self):
        m = self.manager
        for payload in (b"invalid zip", setup_archive("../outside")):
            self.theme = payload
            m.THEME_SHA = hashlib.sha256(payload).hexdigest()
            with self.assertRaises(m.Error):
                m.manage("install")
            self.setup.assert_not_called()
            self.assertFalse(m.PROFILE.exists())
            self.assertFalse(m.CURRENT.is_symlink())
            self.assertFalse(m.DESKTOP.exists())

    def test_interrupted_setup_keeps_fresh_install_retryable(self):
        m = self.manager

        def interrupted(source, profile, restore=False):
            self.simulate_setup(source, profile)
            raise m.Error("interrupted")

        self.setup.side_effect = interrupted
        with self.assertRaises(m.Error):
            m.manage("install")
        self.assertFalse(m.PROFILE.exists())
        self.assertFalse(m.CURRENT.is_symlink())
        self.assertFalse(m.DESKTOP.exists())
        self.setup.side_effect = self.simulate_setup
        m.manage("install")
        self.assertTrue(m.status()["reapertino"])
        self.assertEqual(m.THEME.read_bytes(), b"full theme")

    def test_layout_applied_once_across_upgrade_and_reinstall(self):
        m = self.manager
        m.manage("install")
        self.assertEqual(self.requests, [m.HASH_PAGE, self.url, m.THEME_URL])
        self.assertTrue(m.status()["reapertino"])
        ini = configparser.ConfigParser()
        prefs = m.PROFILE / "reaper.ini"
        ini.read(prefs)
        self.assertEqual(ini["reaper"]["transport_dock_pos"], "3")
        self.assertEqual(ini["reaper"]["lastthemefn5"], str(m.THEME))
        self.assertEqual(ini["reaper"]["mixwnd_dock"], "1")
        self.assertEqual(ini["reaper"]["mixwnd_vis"], "1")
        self.assertEqual(ini["reaper"]["projtimemode"], "6")
        self.assertEqual(ini["reaper"]["linux_audio_mode"], "3")
        self.assertEqual(ini["reaper"]["linux_audio_srate"], "48000")
        personal = "[reaper]\nlastthemefn5=/my/custom.ReaperThemeZip\n"
        prefs.write_text(personal)
        m.THEME.write_bytes(b"my changes")
        self.publish("7.88")
        m.manage("update")
        m.manage("remove")
        m.manage("install")
        m.manage("schedule")
        self.assertEqual(self.requests.count(m.THEME_URL), 1)
        self.setup.assert_called_once()
        self.assertEqual(prefs.read_text(), personal)
        self.assertEqual(m.THEME.read_bytes(), b"my changes")

    def test_concurrent_profile_creation_wins(self):
        m = self.manager
        prefs = m.PROFILE / "reaper.ini"

        def save_during_setup(source, profile, restore=False):
            self.simulate_setup(source, profile)
            m.PROFILE.mkdir()
            prefs.write_text("[reaper]\ncustom=mine\n")

        self.setup.side_effect = save_during_setup
        m.manage("install")
        self.assertEqual(prefs.read_text(), "[reaper]\ncustom=mine\n")
        self.assertFalse(m.THEME.exists())
        self.assertFalse(m.status()["reapertino"])
        self.assertEqual(m.status()["installed_version"], "7.87")

    def test_explicit_layout_and_restore_require_closed_editor(self):
        m = self.manager
        m.PROFILE.mkdir(parents=True)
        prefs = m.PROFILE / "reaper.ini"
        original = "[reaper]\nlinux_audio_srate=44100\ncustom=mine\n"
        prefs.write_text(original)
        m.manage("install")
        m.manage("schedule")
        self.assertFalse(m.status()["reapertino"])
        self.setup.assert_not_called()
        with m.locked("lock", shared=True), self.assertRaises(m.Error):
            m.manage("apply-layout")
        self.setup.assert_not_called()
        m.manage("apply-layout")
        self.assertTrue(m.status()["reapertino"])
        self.assertIn(original, prefs.read_text())
        self.assertEqual(m.THEME.read_bytes(), b"full theme")
        with self.assertRaises(m.Error):
            m.manage("apply-layout")
        with m.locked("lock", shared=True), self.assertRaises(m.Error):
            m.manage("restore-layout")
        self.assertTrue(m.status()["reapertino"])
        self.setup.assert_called_once()
        m.manage("restore-layout")
        self.assertFalse(m.status()["reapertino"])
        self.assertFalse(m.THEME.exists())
        self.assertEqual(prefs.read_text(), original)
        self.assertEqual(m.status()["installed_version"], "7.87")
        with self.assertRaises(m.Error):
            m.manage("restore-layout")
        self.assertEqual(self.setup.call_count, 2)

    def test_existing_theme_files_stay_untouched(self):
        m = self.manager
        m.THEME.parent.mkdir(parents=True)
        m.THEME.write_bytes(b"personal theme")
        m.manage("install")
        self.setup.assert_not_called()
        self.assertNotIn(m.THEME_URL, self.requests)
        self.assertFalse((m.PROFILE / "reaper.ini").exists())
        m.RUNTIME = self.home / "luminux-reaper-runtime"
        m.RUNTIME.touch()
        with mock.patch("os.execv", side_effect=SystemExit), self.assertRaises(SystemExit):
            m.manage("open")
        ini = configparser.ConfigParser()
        ini.read(m.PROFILE / "reaper.ini")
        self.assertEqual(ini["reaper"]["linux_audio_mode"], "3")
        self.assertNotIn("lastthemefn5", ini["reaper"])
        self.publish("7.88")
        m.manage("update")
        m.manage("remove")
        self.assertEqual(m.THEME.read_bytes(), b"personal theme")

    def test_store_and_desktop_dispatch(self):
        m = self.manager
        store = load("cutefish-store")
        app = store.reaper_catalog()[store.REAPER]
        self.assertTrue(app.matches("reaper"))
        self.assertFalse(app.installed)
        self.assertFalse(app.reapertino)
        with self.assertRaises(store.StoreError):
            store.perform(app, "apply-layout")
        m.manage("install")
        app = store.reaper_catalog()[store.REAPER]
        self.assertTrue(app.installed)
        self.assertTrue(app.reapertino)
        with mock.patch.dict(os.environ, LUMINUX_CATALOG_INSTALL="0"), self.assertRaises(store.StoreError):
            store.perform(app, "restore-layout")
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run:
            store.perform(app, "restore-layout")
            self.assertEqual(run.call_args.args[0][-2:], [str(store.REAPER_MANAGER), "restore-layout"])
        self.assertEqual(store.menu_desktop_id(app), "reaper.desktop")
        self.assertEqual(store.shell_launcher(app), m.DESKTOP)
        self.assertEqual(store.launch_args(app)[1][-1], "open")
        self.assertEqual(m.open_args(["--", "-nonewinst", "-bad.rpp"]),
                         [os.path.abspath("-nonewinst"), os.path.abspath("-bad.rpp")])
        self.assertEqual(m.open_args(["-nonewinst", "/project.rpp"]), ["-nonewinst", "/project.rpp"])
        m.RUNTIME = self.home / "luminux-reaper-runtime"
        m.RUNTIME.touch()
        with mock.patch("os.execv", side_effect=SystemExit) as execute, self.assertRaises(SystemExit):
            m.manage("open", ["project name.rpp"])
        self.assertEqual(m.THEME.read_bytes(), b"full theme")
        execute.assert_called_once_with(str(m.RUNTIME), [str(m.RUNTIME), str(m.CURRENT.resolve() / "REAPER/reaper"),
                                                       "project name.rpp"])

    def test_menu_profile_policy_and_uninstall(self):
        m = self.manager
        m.manage("install")
        menus = load("menu_integration")
        profile = menus.discover(m.DESKTOP, "reaper.desktop", None, {})
        self.assertEqual(profile["version"], "7.87")
        self.assertEqual(profile["route"], "dbusmenu")
        self.assertEqual(profile["aliases"], [menus.key("reaper")])
        events = {menus.key("reaper"): [(profile["since"] + 1, "activated")]}
        self.assertEqual(menus.describe(profile, True, True, events)["status"], menus.PARTIAL)
        for event, expected, message in (("reaper-hidden", menus.PARTIAL, "hidden"),
                                         ("reaper-activated", menus.PARTIAL, "unverified"),
                                         ("reaper-restored", menus.FAILED, "restored"),
                                         ("reaper-unsupported-host", menus.FAILED, "SWELL")):
            events[menus.key("reaper")] = [(profile["since"] + 2, event), (profile["since"] + 3, "activated")]
            result = menus.describe(profile, True, True, events)
            self.assertEqual(result["status"], expected)
            self.assertIn(message, result["reason"])
        self.assertEqual(menus.run("allowed", "reaper.desktop"), 0)
        menus.write(menus.CONFIG, dict(schema=1, automatic=True, disabled=["reaper.desktop"]))
        self.assertEqual(menus.run("allowed", "reaper.desktop"), 1)
        self.assertEqual(menus.run("allowed", "other.desktop"), 0)
        self.publish("7.88")
        m.manage("update")
        updated = menus.discover(m.DESKTOP, "reaper.desktop", None, profile)
        self.assertEqual(updated["version"], "7.88")
        self.assertEqual(menus.run("allowed", "reaper.desktop"), 1)
        managed = m.ROOT / "reaper_luminux.so"
        managed.write_bytes(b"test")
        link = self.home / ".config/REAPER/UserPlugins/reaper_luminux.so"
        link.parent.mkdir(parents=True)
        link.symlink_to(managed)
        m.manage("remove")
        self.assertFalse(link.is_symlink())
        self.assertFalse(managed.exists())
        m.manage("install")
        link.write_bytes(b"personal")
        m.manage("remove")
        self.assertEqual(link.read_bytes(), b"personal")

    def test_first_run_preserves_settings_and_respects_menu_opt_out(self):
        runtime = load("reaper_runtime")
        m = self.manager
        m.manage("install")
        auth = self.home / "Xauthority"
        auth.touch(mode=0o600)
        (self.home / "reaper-x11.json").write_text(json.dumps(dict(DISPLAY=":25", XAUTHORITY=str(auth))))
        prefs = self.home / ".config/REAPER/reaper.ini"
        argv = ["/publisher/reaper", "/path/to/project.rpp"]
        with mock.patch.dict(os.environ, WAYLAND_DISPLAY="cutefish-0", XDG_RUNTIME_DIR=str(self.home),
                             DISPLAY=":1", LUMINUX_REAPER_MENU="1"), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=1)) as policy, \
                mock.patch.object(runtime, "extension") as extension, \
                mock.patch("os.execv", side_effect=SystemExit) as execute:
            with self.assertRaises(SystemExit):
                runtime.launch(argv)
            execute.assert_called_once_with(argv[0], argv)
            self.assertEqual(policy.call_args.args[0][-2:], ["allowed", "reaper.desktop"])
            extension.assert_not_called()
            self.assertNotIn("LUMINUX_REAPER_MENU", os.environ)
            self.assertEqual(os.environ["DISPLAY"], ":25")
            personal = "[reaper]\ncustom=mine\n"
            prefs.write_text(personal)
            policy.return_value.returncode = 0
            with self.assertRaises(SystemExit):
                runtime.launch(argv)
            extension.assert_called_once()
            self.assertEqual(os.environ["LUMINUX_REAPER_MENU"], "1")
            self.assertEqual(prefs.read_text(), personal)

    def test_update_failure_keeps_installed_release(self):
        m = self.manager
        m.manage("install")
        old = m.CURRENT.resolve()
        self.publish("7.88")
        self.package += b"bad"
        with self.assertRaises(m.Error):
            m.manage("update")
        self.publish("7.87", binary=ELF + b"repacked")
        with self.assertRaises(m.Error):
            m.manage("update")
        self.html = page(m.MINIMUM, m.MINIMUM_SHA)
        with self.assertRaises(m.Error):
            m.manage("update")
        self.publish("7.88", binary=b"wrong architecture")
        with self.assertRaises(m.Error):
            m.manage("update")
        symlink = tarfile.TarInfo(PREFIX + "alias")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = str(self.home)
        for unsafe in (symlink, tarfile.TarInfo(PREFIX + "../../outside"), tarfile.TarInfo("/absolute")):
            self.publish("7.88", extra=unsafe)
            with self.assertRaises(m.Error):
                m.manage("update")
        self.assertEqual(m.CURRENT.resolve(), old)
        self.assertTrue((old / "REAPER/reaper").is_file())
        self.assertEqual(m.DESKTOP.read_bytes(), m.ENTRY)

    def test_no_overwrites_or_concurrent_removal(self):
        m = self.manager
        with mock.patch("os.geteuid", return_value=0), self.assertRaises(m.Error):
            m.manage("install")
        with mock.patch.dict(os.environ, LUMINUX_CATALOG_INSTALL="0"), self.assertRaises(m.Error):
            m.manage("install")
        self.assertFalse(self.requests)
        m.DESKTOP.parent.mkdir(exist_ok=True)
        m.DESKTOP.write_text("personal")
        with self.assertRaises(m.Error):
            m.manage("install")
        self.assertEqual(m.DESKTOP.read_text(), "personal")
        m.DESKTOP.unlink()
        m.manage("install")
        old = m.CURRENT.resolve()
        self.publish("7.88")
        with (m.ROOT / "lock").open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            with self.assertRaises(m.Error):
                m.manage("remove")
            with self.assertRaises(m.Error):
                m.manage("update")
            self.assertEqual(m.CURRENT.resolve(), old)
        with m.locked("transaction"), mock.patch("os.execv", side_effect=SystemExit), self.assertRaises(SystemExit):
            m.manage("open")
        m.DESKTOP.write_text("edited")
        with self.assertRaises(m.Error):
            m.manage("remove")
        self.assertEqual(m.DESKTOP.read_text(), "edited")
        self.assertEqual(m.status()["installed_version"], "7.87")

    def test_interrupted_activation_and_user_changes(self):
        m = self.manager
        m.manage("install")
        old = m.CURRENT.resolve()
        project = old / "REAPER/personal.rpp"
        project.write_text("keep")
        self.publish("7.88")
        with mock.patch.object(Path, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            m.manage("update")
        self.assertEqual(m.CURRENT.resolve(), old)
        self.assertEqual(m.DESKTOP.read_bytes(), m.ENTRY)
        m.manage("update")
        self.assertEqual(m.status()["installed_version"], "7.88")
        self.assertEqual(project.read_text(), "keep")
        m.manage("remove")
        self.assertEqual(project.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
