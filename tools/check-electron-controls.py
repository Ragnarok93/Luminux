#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reversible profile defaults. GUI execution is in check_menu_apps.py."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ASSET = Path(__file__).resolve().parents[1] / "app/src/main/assets/electron_controls.py"
API = runpy.run_path(str(ASSET))["sync"].__globals__


class EditorControls(unittest.TestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.root = Path(ctx.enter_context(tempfile.TemporaryDirectory()))
        self.config = self.root / ".config"
        self.profile = self.config / "VSCodium"
        self.user = self.profile / "User"
        self.path = self.user / "settings.json"
        self.product = self.root / "share/codium/resources/app/product.json"
        self.product.parent.mkdir(parents=True)
        self.product.write_text('{"nameShort":"VSCodium","applicationName":"codium"}')
        exe = self.root / "share/codium/codium"
        exe.touch(mode=0o700)
        self.apps = [dict(id="com.visualstudio.CodeOSS.desktop", executable=str(exe))]
        ctx.enter_context(patch.dict(API, SHARE=self.root / "share"))
        ctx.enter_context(patch.dict(os.environ, LUMINUX_CATALOG_INSTALL="1",
                                     XDG_CONFIG_HOME=str(self.config), WAYLAND_DISPLAY="cutefish-0"))

    def sync(self, enabled=True):
        API["sync"](self.apps, {"automatic": True,
                                "disabled": [] if enabled else [self.apps[0]["id"]]})

    def test_install_and_restore(self):
        self.sync()
        self.assertEqual(self.path.read_bytes(), API["NEW"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        original = self.path.stat().st_ino
        self.sync()
        self.assertEqual(self.path.stat().st_ino, original)
        self.sync(False)
        self.assertFalse(self.path.exists())

    def test_migrate_jsonc_without_reformatting(self):
        self.user.mkdir(parents=True)
        for raw in (b"{}", b"{ }\n", b"{  /* empty */ }",
                    b'\xef\xbb\xbf// {\r\n{\r\n"key": ["// x", "/* y */",], // note\r\n}\r\n',
                    b'{"editor.fontFamily": "x", "a": {"b": 42,}, /* } */ }'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                self.path.chmod(0o640)
                self.sync()
                self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
                parsed, _ = API["decode"](self.path.read_text())
                self.assertEqual(parsed.pop(API["KEY"]), "native")
                self.assertEqual(parsed, API["decode"](raw.decode())[0])
                self.sync(False)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_user_edits_unchanged(self):
        self.sync()
        raw = self.path.read_bytes().replace(b'"native"', b'"custom"')
        self.path.write_bytes(raw)
        self.sync(False)
        self.sync()
        self.assertEqual(self.path.read_bytes(), raw)

    def test_custom_malformed_and_busy_untouched(self):
        self.user.mkdir(parents=True)
        for raw in (b'{"window.titleBarStyle":"custom"}', b'{"window.controlsStyle":"hidden"}',
                    b'{ "window": {"titleBarStyle":"custom"} }', b'{"window.titleBarStyle":"native"}',
                    b'{"a":1,"a":2}', b'{"foo":"unterminated}', b'{} /* invalid', b'{"key": [1,,]}',
                    b'{"a":NaN}',
                    b'{,}', b'[]', b'', b'\xff', b' ' * API["LIMIT"] + b'{}'):
            self.path.write_bytes(raw)
            self.sync()
            self.sync(False)
            self.assertEqual(self.path.read_bytes(), raw)
        self.path.write_bytes(b"{}")
        (self.profile / "SingletonLock").symlink_to("hostname-34")
        self.sync()
        self.assertEqual(self.path.read_bytes(), b"{}")

    def test_skip_links_and_unverified_products(self):
        self.user.mkdir(parents=True)
        target = self.root / "other.json"
        target.write_text("{}")
        self.path.symlink_to(target)
        self.sync()
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(), "{}")
        self.path.unlink()
        os.link(target, self.path)
        self.sync()
        self.assertEqual(self.path.read_text(), "{}")
        self.path.unlink()
        for variable, value in (("LUMINUX_CATALOG_INSTALL", "0"), ("WAYLAND_DISPLAY", "other")):
            with patch.dict(os.environ, {variable: value}):
                self.sync()
                self.assertFalse(self.path.exists())
        self.product.write_text(json.dumps(dict(nameShort="../Other", applicationName="codium")))
        self.sync()
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root / "Other").exists())


if __name__ == "__main__":
    unittest.main()
