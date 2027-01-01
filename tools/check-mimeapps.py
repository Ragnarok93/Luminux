# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise chooser state and removal in an isolated ARM64 Linux Home."""
import faulthandler
import os
import subprocess
from pathlib import Path
import runpy
import tempfile
from unittest.mock import Mock, call, patch

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QLineEdit, QListWidget, QPushButton

faulthandler.dump_traceback_later(25)
qt = QApplication(["default-apps-test"])
qt.setQuitOnLastWindowClosed(False)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    os.environ.update(XDG_DATA_HOME=tmp, XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_DIRS=str(root / "other"))
    # Keep the guest MIME database even while hiding its list of applications.
    (root / "other").mkdir()
    (root / "other/mime").symlink_to("/usr/share/mime", target_is_directory=True)
    apps = root / "applications"
    apps.mkdir()
    doc = root / "some #file 100%.txt"
    doc.write_text("hello")
    other = root / "second.txt"
    other.write_text("world")
    d = runpy.run_path("/tmp/luminux-defaults")
    api = d["main"].__globals__
    browser = runpy.run_path("/tmp/luminux-browser")
    config = api["CONFIG"]
    config.parent.mkdir()
    config.write_text("# Keep this comment\n[Default Applications]\nimage/png=keep.desktop;\n"
                      "x-scheme-handler/https=old.desktop;\ntext/plain=missing.desktop;\n"
                      "[Added Associations]\ntext/plain=handler.desktop;\n")
    assert browser["default_browser"]({"firefox-esr": "Firefox ESR"}) == ""
    assert browser["default_browser"]({"old": "Old"}) == "old"
    assert d["reset"](["x-scheme-handler/https"]) and not browser["mime"]("x-scheme-handler/https")
    assert "# Keep this comment" in config.read_text()
    assert not d["reset"](["image/png\ntext/plain"])
    assert d["preferences"]()["image/png"] == "keep.desktop;"
    for key, exe, flags in (("handler","/bin/true",""), ("another","/bin/true",""),
                            ("bad","/missing/executable",""), ("hidden","/bin/true","Hidden=true"),
                            ("wrapper","/tmp/luminux-defaults",""), ("stale","/bin/true","TryExec=/missing"),
                            ("terminal","/bin/true","Terminal=true")):
        (apps / (key + ".desktop")).write_text("[Desktop Entry]\nType=Application\nName=" + key +
              "\nExec=" + exe + " %F\nMimeType=text/plain;\n" + flags + "\n")
    assert sorted(d["installed"]()) == ["another.desktop", "handler.desktop"]
    assert not d["chosen"]("text/plain", d["installed"](), d["preferences"]())

    def unexpected_error(parent, title, message):
        # Never leave an unseen modal warning waiting for input on CI.
        raise AssertionError((title, message, config.read_text()))

    d["QMessageBox"].warning = unexpected_error

    def press(text):
        print("Choosing", text)
        w = qt.activeModalWidget()
        next(b for b in w.findChildren(QPushButton) if b.text() == text).click()

    def cancel():
        press("Cancel")

    def select():
        w = qt.activeModalWidget()
        w.findChild(QLineEdit).setText("handler")
        assert w.findChild(QListWidget).count() == 1
        press("Always open")

    for file in (doc, other):
        assert d["QMimeDatabase"]().mimeTypeForFile(str(file)).name() == "text/plain"
    subprocess.run(["/usr/bin/gio", "mime", "text/csv", "another.desktop"], check=True)
    assert d["preferences"]()["text/csv"].split(";")[0] == "another.desktop"

    site = "https://example.org"
    assert browser["valid_login"]("http://example.org", web=True)
    assert not browser["valid_login"]("http://example.org")
    with patch.dict(browser["route_link"].__globals__, installed_browsers=lambda: {"another": "Browser"},
                    launch_link=Mock(return_value="")):
        QTimer.singleShot(10, lambda: press("Open once"))
        assert browser["route_link"](site) == 0
        assert not browser["mime"]("x-scheme-handler/https")
        QTimer.singleShot(10, lambda: press("Always open"))
        assert browser["route_link"](site) == 0
        assert all(browser["mime"](t) == "another" for t in browser["WEB_TYPES"])
        assert browser["route_link"](site) == 0
        assert d["reset"](browser["WEB_TYPES"])
        print("Verified first browser choice, persistence and reset")

    with patch.dict(api, launch=Mock(return_value=True)):
        QTimer.singleShot(10, cancel)
        assert d["dispatch"]([doc.as_uri()]) == 1
        api["launch"].assert_not_called()
        QTimer.singleShot(10, select)
        assert d["dispatch"]([doc.as_uri(), str(other)]) == 0
        assert api["launch"].call_count == 1
        assert api["launch"].call_args.args[0] == "handler.desktop"
        assert api["launch"].call_args.args[2] == [str(doc), str(other)]
        assert d["preferences"]()["text/plain"].split(";")[0] == "handler.desktop"
        assert d["dispatch"]([str(doc)]) == 0
        assert api["launch"].call_count == 2
        QTimer.singleShot(10, cancel)
        assert d["dispatch"]([str(doc)], True) == 1
        assert api["launch"].call_count == 2
        (apps / "handler.desktop").unlink()
        QTimer.singleShot(10, cancel)
        assert d["dispatch"]([str(other)]) == 1
        assert api["launch"].call_count == 2

    def edit():
        w = qt.activeModalWidget()
        search = w.findChild(QLineEdit)
        search.setText("not-a-registered-file-type")
        search.setText("video/avi")
        listing = w.findChild(QListWidget)
        matches = [listing.item(i).data(d["ROLE"]) for i in range(listing.count())
                   if not listing.item(i).isHidden()]
        assert matches == [d["canonical"]("video/avi")], matches
        search.setText("text/plain")
        assert w.findChild(QListWidget).currentItem().data(d["ROLE"]) == "text/plain"
        QTimer.singleShot(10, lambda: press("Ask first"))
        press("Choose…")
        press("Done")

    (apps / "handler.desktop").write_text((apps / "another.desktop").read_text())
    video = d["canonical"]("video/avi")
    assert video == d["canonical"]("video/x-msvideo")
    (apps / "player.desktop").write_text("[Desktop Entry]\nName=Player\nType=Application\n"
                                        "Exec=/bin/true %f\nMimeType=video/avi;video/x-msvideo;\n")
    assert d["save"]("video/avi", "player.desktop")
    assert d["preferences"]()[video].split(";")[0] == "player.desktop"
    assert d["chosen"](video, d["installed"](), {"video/avi": "player.desktop;"}) == "player.desktop"
    QTimer.singleShot(10, edit)
    d["manage"]()
    assert d["reset"](["video/avi"]) and video not in d["preferences"]()
    print("Verified canonical file types and alias search")
    assert "text/plain" not in d["preferences"]()
    assert "image/png" in d["preferences"]() and "[Added Associations]" in config.read_text()
    with patch.dict(api, start=Mock()):
        assert d["dispatch"](["file://other/share/report.txt"]) == 64
        assert d["dispatch"](["javascript:bad"]) == 64
        api["start"].assert_not_called()
        file = root / "run.desktop"
        file.write_text("[Desktop Entry]\nType=Application\nExec=/bin/true\n")
        assert d["dispatch"]([str(file)]) == 0
        api["start"].assert_called_once_with([d["FILES"], "--select", str(file)])
    print("Verified installed choices, cancellation, one decision for a batch, removal, reset and launcher safety")

    # Exercise the session files used by both shells. This makes no changes
    # to the user's applications directory or existing MIME preferences.
    package = root / "sample #100% ; $(echo test).deb"
    package.write_bytes(b"!<arch>\n")
    second = root / "-other.DEB"
    second.touch()
    session = root / "session"
    entry = session / "applications/luminux-deb.desktop"
    kind = d["DEB_TYPES"][0]
    previous = config.read_bytes()
    with patch.dict(os.environ, XDG_DATA_DIRS=f"{session}:{root}/other", LUMINUX_CATALOG_INSTALL="1"), \
         patch.dict(api, STORE="/bin/true", DEB_ENTRY=entry, start=Mock()):
        d["register_deb"]()
        assert "NoDisplay=true" in entry.read_text() and "Exec=/bin/true --deb %f" in entry.read_text()
        assert not (apps / entry.name).exists()

        def gio_default():
            return subprocess.check_output(["/usr/bin/gio", "mime", kind],
                                           text=True).splitlines()[0].split()[-1]

        assert gio_default() == entry.name
        primary, others = d["choices"]("text/plain", d["installed"]())
        assert entry.name not in primary | others
        assert d["dispatch"]([package.as_uri(), str(second)]) == 0
        assert api["start"].call_args_list == [call(["/bin/true", "--deb", str(file)])
                                               for file in (package, second)]
        api["start"].reset_mock()
        for url in ("file://other/share/app.deb", "file:///tmp/app.deb?x", "file:///tmp/app%00.deb"):
            assert d["dispatch"]([url]) == 64
        with patch.dict(os.environ, LUMINUX_CATALOG_INSTALL="0"), patch.object(d["QMessageBox"], "warning") as warning:
            assert d["dispatch"]([str(package)]) == 1
            assert "Trust this Cutefish desktop" in warning.call_args.args[-1]
        QTimer.singleShot(10, cancel)
        assert d["dispatch"]([str(package)], True) == 1
        api["start"].assert_not_called()
        assert config.read_bytes() == previous

        # Upgraded installations can have per-desktop overrides or a legacy
        # data-home association. NoDisplay hides a launcher, not a saved choice.
        legacy = apps / "mimeapps.list"
        override = config.with_name("cutefish-mimeapps.list")
        viewer = apps / "package-viewer.desktop"
        viewer.write_text("[Desktop Entry]\nType=Application\nName=View package\nNoDisplay=true\n"
                          f"Exec=/bin/true %f\nMimeType={kind};\n")
        (apps / "another.desktop").write_text("[Desktop Entry]\nType=Application\nName=Another\n"
                                              f"Exec=/bin/true %f\nMimeType={kind};\n")
        (apps / "mimeinfo.cache").write_text(f"[MIME Cache]\n{kind}=another.desktop;{viewer.name};\n")
        assert viewer.name not in d["installed"]()
        legacy.write_text(f"[Default Applications]\n{kind}={viewer.name};\n")
        with patch.dict(os.environ, XDG_CURRENT_DESKTOP="Cutefish:labwc"), \
             patch.dict(api, launch=Mock(return_value=True)):
            assert gio_default() == viewer.name
            assert d["dispatch"]([str(package)]) == 0
            assert api["launch"].call_args.args[0] == viewer.name
            primary, others = d["choices"]("text/plain", d["installed"]())
            assert viewer.name not in primary | others
            override.write_text(f"[Default Applications]\n{kind}=another.desktop;\n")
            assert gio_default() == "another.desktop"
            assert d["dispatch"]([package.as_uri()]) == 0
            assert api["launch"].call_args.args[0] == "another.desktop"
        override.unlink()
        legacy.unlink()
        assert config.read_bytes() == previous

        # Retain a different user-selected handler for plain opens. Open
        # With can choose the Store for one file without changing that choice.
        assert d["save"](kind, "another.desktop")
        assert gio_default() == "another.desktop"
        with patch.dict(api, launch=Mock(return_value=True)):
            assert d["dispatch"]([str(package)]) == 0
            assert api["launch"].call_args.args[0] == "another.desktop"
        with patch.dict(api, pick=Mock(return_value=(entry.name, False))):
            assert d["dispatch"]([str(package)], True) == 0
        api["start"].assert_called_once_with(["/bin/true", "--deb", str(package)])
        assert gio_default() == "another.desktop"
        assert d["reset"]([kind])
        assert d["chosen"](kind, d["installed"](), d["preferences"]()) == entry.name
    print("Verified the session Debian installer, local URI routing, trust, Open With and user preferences")
