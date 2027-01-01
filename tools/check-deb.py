#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged peer for the disposable Debian guest in ci/artcraft-guest.sh."""
import errno
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
from unittest.mock import patch

assert os.geteuid() != 0
root = Path("/tmp/deb-test")
store = runpy.run_path("/tmp/luminux-store")
installer = runpy.run_path("/tmp/deb_installer.py")
versions = {"first.deb": ("1.0-1", "arm64"), "next.DEB": ("2.0-1", "all")}


def fixtures():
    # No maintainer scripts or executable payload. Use a real desktop entry
    # to test discovery of a package absent from the Debian catalog.
    tree = root / "fixture"
    (tree / "DEBIAN").mkdir(parents=True)
    apps = tree / "usr/share/applications"
    apps.mkdir(parents=True)
    (apps / "luminux-demo.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Luminux Demo\nExec=/bin/true\nTerminal=false\n")
    for name, (version, arch) in {**versions, "wrong.deb": ("1.0-1", "amd64")}.items():
        (tree / "DEBIAN/control").write_text(
            f"Package: luminux-demo\nVersion: {version}\nArchitecture: {arch}\n"
            "Maintainer: CI <ci@example.org>\nDescription: Luminux package fixture\n")
        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", tree, root / name], check=True)
    (root / "bad.deb").write_bytes(b"!<arch>\ncorrupt")
    (root / "link.deb").symlink_to(root / "first.deb")
    for name in ("wrong.deb", "bad.deb", "link.deb"):
        try:
            installer["prepare"](root / name)
        except ValueError:
            continue
        except OSError as error:
            assert name == "link.deb" and error.errno == errno.ELOOP
            continue
        raise AssertionError(f"Accepted {name}")


def review(action, path):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QMessageBox

    version, arch = versions[path.name]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    pending = Path(f"/tmp/luminux-deb-{digest}.deb")
    marker = Path(f"/tmp/luminux-install-debfile-{digest}.request")
    assert not marker.exists() and not pending.exists()
    item, temporary = installer["prepare"](path)
    assert (item.package, item.version, item.architecture, item.digest) == ("luminux-demo", version, arch, digest)
    assert item.previous == ("1.0-1" if action == "Update" else "")
    assert installer["publish"](temporary, digest) == pending
    assert pending.read_bytes() == path.read_bytes()
    pending.unlink()

    dialogs = []
    real_exec = QMessageBox.exec

    def respond(box):
        cancel = box.button(QMessageBox.StandardButton.Cancel)
        yes = box.button(QMessageBox.StandardButton.Yes)
        dialogs.append((yes.text() if yes else None, bool(cancel and box.defaultButton() == cancel),
                        marker.exists(), pending.exists()))
        target = cancel if action == "cancel" else yes
        QTimer.singleShot(0, target.click if target else box.reject)
        result = real_exec(box)
        QTimer.singleShot(1000, QApplication.instance().quit)
        return result

    with patch.object(QMessageBox, "exec", respond), patch.object(sys, "argv", ["/tmp/luminux-store", "--deb", str(path)]):
        store["main"]()
    assert dialogs == [("Update" if action == "Update" else "Install", True, False, False)], dialogs
    if action == "cancel":
        assert not pending.exists() and not marker.exists()
    else:
        assert marker.read_bytes() == b"" and pending.read_bytes() == path.read_bytes()
        assert pending.stat().st_mode & 0o777 == 0o600
    print("Verified local package confirmation", action, version, arch)


if sys.argv[1] == "fixtures":
    fixtures()
elif sys.argv[1] == "installed":
    app = store["catalog"]()["luminux-demo"]
    assert app.installed and (app.version, app.architecture) == versions[sys.argv[2]], app
    assert store["launch_args"](app) == ("/usr/bin/gio", ["launch", "/usr/share/applications/luminux-demo.desktop"])
    print("Verified installed local package and desktop launcher", app.version, app.architecture)
else:
    review(sys.argv[1], root / sys.argv[2])
