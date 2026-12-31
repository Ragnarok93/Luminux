#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run under xvfb-run. Exercise GTK-VNC with a real private TigerVNC socket."""
import os
from pathlib import Path
import runpy
import signal
import socket
import subprocess
import sys
import tempfile
import time

os.environ["GDK_BACKEND"] = "x11"
viewer = Path(__file__).resolve().parents[1] / "app/src/main/assets/kvm_viewer.py"
api = runpy.run_path(sys.argv[1] if len(sys.argv) > 1 else str(viewer))
Viewer, GLib, Gtk = api["Viewer"], api["GLib"], api["Gtk"]


def smoke(path):
    window = Viewer()
    captured = []

    def confirm():
        for dialog in Gtk.Window.list_toplevels():
            if isinstance(dialog, Gtk.MessageDialog) and dialog.get_visible():
                dialog.response(Gtk.ResponseType.ACCEPT)
                return False
        return True

    def inspect():
        display = window.display
        if window.spinner.get_visible():
            return True
        image = display.get_pixbuf()
        if not image:
            return True
        captured.append((image.get_width(), image.get_height(), display.get_scaling(),
                         display.get_keep_aspect_ratio(), display.get_read_only(),
                         display.get_keyboard_grab(), display.get_pointer_grab()))
        display.send_pointer(120, 100, 0)
        display.send_keys([ord("a")])
        os.kill(os.getpid(), signal.SIGUSR1)
        window.tab.clicked()
        window.shell.clicked()
        window.window.close()
        GLib.timeout_add(100, confirm)
        return False

    GLib.timeout_add(100, inspect)
    GLib.timeout_add_seconds(15, window.failed)
    read_fd, write_fd = os.pipe()
    saved = os.dup(1)
    try:
        os.dup2(write_fd, 1)
        os.close(write_fd)
        assert window.run(path, timeout=8) == 0
        os.set_blocking(read_fd, False)
        assert os.read(read_fd, 128) == b"tab\nterminal\n"
    finally:
        os.dup2(saved, 1)
        os.close(saved)
        os.close(read_fd)
    assert captured == [(960, 540, True, True, False, False, False)], captured


with tempfile.TemporaryDirectory() as folder:
    # A live QEMU socket alone must not count as a working guest display.
    stalled = folder + "/no-frame"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as service:
        service.bind(stalled)
        service.listen(1)
        assert Viewer().run(stalled, timeout=1) == 1
    path = folder + "/rfb"
    with subprocess.Popen(["Xtigervnc", f":{1000 + os.getpid() % 5000}", "-geometry", "960x540",
                           "-nolisten", "tcp", "-rfbport", "-1", "-rfbunixpath", path,
                           "-SecurityTypes", "None", "-SendCutText=0", "-AcceptCutText=0",
                           "-retro", "-noreset"]) as server:
        try:
            for _ in range(100):
                assert server.poll() is None, "TigerVNC exited"
                if Path(path).is_socket():
                    break
                time.sleep(.05)
            assert Path(path).is_socket()
            smoke(path)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
print("GTK-VNC received the private guest display, stopped on close and rejected a stalled boot")
