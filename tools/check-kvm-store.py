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
    entry = next(b for b in window.scroll.findChildren(QPushButton) if b.text() == "KVM browser…")
    assert entry.isVisible() and entry.isEnabled()

    def choose(action, key="", *, direct=False):
        errors = []

        def interact():
            dialog = qt.activeModalWidget()
            try:
                assert isinstance(dialog, QDialog) and dialog.windowTitle() == "KVM browser"
                labels = " ".join(w.text() for w in dialog.findChildren(QLabel))
                assert "1.5 GiB" in labels and "clipboard" in labels
                assert "/home/luminux" in labels and "private keys" in labels
                buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
                combo = dialog.findChild(QComboBox)
                if action in ("Install", "Rebuild"):
                    assert combo is None and "Open" not in buttons and "5 GiB" in labels
                else:
                    assert "Rebuild" in buttons and "Install" not in buttons
                    assert combo.accessibleName() == "Temporary guest app"
                    assert combo.itemText(0) == "Chromium only"
                    assert combo.currentData() == (key if direct else "")
                    assert combo.itemText(combo.findData("codex")) == "Chromium + OpenAI Codex"
                    combo.setCurrentIndex(combo.findData(key))
                assert buttons[action].isEnabled()
                buttons[action].click()
            except Exception as exc:
                errors.append(exc)
                if dialog:
                    dialog.reject()

        QTimer.singleShot(0, interact)
        if direct:
            next(b for b in window.scroll.findChildren(QPushButton)
                 if b.accessibleName() == "KVM… OpenAI Codex").click()
        else:
            entry.click()
        if errors:
            raise errors[0]

    assert kvm_session.installed() and not marker.exists()
    with patch.object(kvm_session, "launch", return_value=True) as launch:
        workspace = next(b for b in window.scroll.findChildren(QPushButton) if b.text() == "Linux workspace…")
        def select_workspace():
            dialog = qt.activeModalWidget()
            assert dialog.windowTitle() == "Linux workspace"
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            if os.sysconf("SC_PAGE_SIZE") == 4096:
                assert "Set up direct FEX" in buttons and "Run x86-64 file…" in buttons
            resources, programs = dialog.findChildren(QComboBox)
            assert resources.currentIndex() == 1 and programs.currentIndex() == 0
            programs.setCurrentIndex(programs.findData("codex"))
            buttons["Start"].click()
        QTimer.singleShot(0, select_workspace)
        workspace.click()
        launch.assert_called_once_with("", "system-1-0-0/codex")
        launch.reset_mock()
        choose("Close")
        launch.assert_not_called()
        for key in ("", "codex"):
            choose("Open", key)
            launch.assert_called_once_with("", key)
            launch.reset_mock()
        choose("Open", "codex", direct=True)
        launch.assert_called_once_with("", "codex")
        launch.reset_mock()
        marker_version = kvm_session.ROOT / "home-v1"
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
        entry = next(b for b in window.scroll.findChildren(QPushButton) if b.text() == "KVM browser…")
        with patch.object(kvm_session, "ROOT", Path("/tmp/missing-kvm-image")):
            choose("Install")
        launch.assert_not_called()
    assert marker.is_file() and marker.read_bytes() == b""
    marker.unlink()
    window.close()
    return 0


with patch.object(QApplication, "exec", inspect):
    assert store["window"](store["coding_catalog"]()) == 0
print("Verified Store KVM setup request, cancellation, Chromium only and Chromium with installed Codex")
