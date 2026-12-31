#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the staged Store after the real Codex install in the CI chroot."""
import os
from pathlib import Path
import runpy
import sys
from unittest.mock import patch

os.environ.update(QT_QPA_PLATFORM="offscreen", LUMINUX_CATALOG_INSTALL="1", LUMINUX_KVM="1")
sys.path.insert(0, "/tmp")
import kvm_session
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QPushButton

store = runpy.run_path("/tmp/cutefish-store.py")
marker = Path("/tmp/luminux-install-luminux-kvm.request")


def inspect(qt):
    window = next(w for w in qt.topLevelWidgets() if w.objectName() == "store")
    next(b for b in window.group.buttons() if b.accessibleName() == "AI").click()
    qt.processEvents()
    assert window.heading.text() == "AI"
    def choose(action):
        errors = []
        entry = next(b for b in window.scroll.findChildren(QPushButton) if b.text() == "App compatibility…")
        assert entry.isVisible() and entry.isEnabled()
        assert not any(b.text() in ("Linux workspace…", "KVM…", "KVM browser…")
                       for b in window.scroll.findChildren(QPushButton) if b.isVisible())

        def interact():
            dialog = qt.activeModalWidget()
            try:
                assert isinstance(dialog, QDialog) and dialog.windowTitle() == "App compatibility"
                labels = " ".join(w.text() for w in dialog.findChildren(QLabel))
                assert "automatically" in labels and "clipboard" in labels
                assert "/home/luminux" in labels and "private keys" in labels
                buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
                assert dialog.findChild(QComboBox) is None
                if action in ("Install", "Rebuild"):
                    assert "Open Chromium" not in buttons and "5 GiB" in labels
                else:
                    assert "Rebuild" in buttons and "Install" not in buttons
                assert buttons[action].isEnabled()
                if action == "Advanced Linux workspace…":
                    QTimer.singleShot(0, select_workspace)
                buttons[action].click()
            except Exception as exc:
                errors.append(exc)
                if dialog:
                    dialog.reject()

        QTimer.singleShot(0, interact)
        entry.click()
        if errors:
            raise errors[0]

    assert kvm_session.installed() and not marker.exists()
    with patch.object(kvm_session, "launch", return_value=True) as launch:
        def select_workspace():
            dialog = qt.activeModalWidget()
            assert dialog.windowTitle() == "Linux workspace"
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            if os.sysconf("SC_PAGE_SIZE") == 4096:
                assert "Set up direct FEX" in buttons and "Run x86-64 file…" in buttons
            programs, = dialog.findChildren(QComboBox)
            assert programs.currentIndex() == 0 and programs.findData("codex") > 0
            programs.setCurrentIndex(programs.findData("codex"))
            buttons["Start"].click()
        choose("Advanced Linux workspace…")
        launch.assert_called_once_with("", "system-1-1-1/codex")
        launch.reset_mock()
        choose("Close")
        launch.assert_not_called()
        choose("Open Chromium")
        launch.assert_called_once_with("")
        launch.reset_mock()
        marker_version = kvm_session.ROOT / "integrated-v1"
        marker_version.unlink()
        try:
            assert not kvm_session.installed()
            choose("Rebuild")
            assert marker.read_bytes() == b""
            marker.unlink()
        finally:
            marker_version.touch()
        window.awaiting = 0
        qt.processEvents()
        with patch.object(kvm_session, "ROOT", Path("/tmp/missing-kvm-image")):
            choose("Install")
        launch.assert_not_called()
    assert marker.is_file() and marker.read_bytes() == b""
    marker.unlink()
    window.close()
    return 0


with patch.object(QApplication, "exec", inspect):
    assert store["window"](store["coding_catalog"]()) == 0
print("Verified integrated Store setup, cancellation, Chromium, image migration and advanced workspace")
