# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise chooser state and removal in an isolated ARM64 Linux Home."""
import os
from pathlib import Path
import runpy
import tempfile
from unittest.mock import Mock, patch

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QLineEdit, QListWidget, QPushButton

qt = QApplication(["default-apps-test"])
qt.setQuitOnLastWindowClosed(False)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    os.environ.update(XDG_DATA_HOME=tmp, XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_DIRS=str(root / "other"))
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

    def press(text):
        w = qt.activeModalWidget()
        next(b for b in w.findChildren(QPushButton) if b.text() == text).click()

    def cancel():
        press("Cancel")

    def select():
        w = qt.activeModalWidget()
        w.findChild(QLineEdit).setText("handler")
        assert w.findChild(QListWidget).count() == 1
        press("Always open")

    with patch.dict(api, launch=Mock(return_value=True)):
        QTimer.singleShot(10, cancel)
        assert d["dispatch"]([doc.as_uri()]) == 1
        api["launch"].assert_not_called()
        QTimer.singleShot(10, select)
        assert d["dispatch"]([doc.as_uri(), str(other)]) == 0
        assert api["launch"].call_count == 1
        assert api["launch"].call_args.args[0] == "handler.desktop"
        assert api["launch"].call_args.args[2] == [str(doc), str(other)]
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
        search.setText("text/plain")
        assert w.findChild(QListWidget).currentItem().data(d["ROLE"]) == "text/plain"
        QTimer.singleShot(10, lambda: press("Ask first"))
        press("Choose…")
        press("Done")

    (apps / "handler.desktop").write_text((apps / "another.desktop").read_text())
    QTimer.singleShot(10, edit)
    d["manage"]()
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
