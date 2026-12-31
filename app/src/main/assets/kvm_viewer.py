#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Show one guest display. The session owner stops QEMU when we exit."""
import os
import json
import runpy
import threading
import resource
import signal
import socket
import stat
import struct
import sys

if __name__ == "__main__":
    # An early present request must not terminate the viewer during imports.
    signal.signal(signal.SIGUSR1, signal.SIG_IGN)

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkVnc", "2.0")
from gi.repository import GLib, Gtk, GtkVnc


SYSTEM = os.getenv("LUMINUX_SYSTEM_VIEW") == "1"
APP = os.getenv("LUMINUX_APP_TITLE", "")


class Viewer:
    def __init__(self):
        self.window = Gtk.Window(title=APP or "Linux workspace")
        monitor = self.window.get_display().get_monitor(0)
        area = monitor.get_workarea() if monitor else None
        width = min(1280, int(area.width * .9), int(area.height * 1.4)) if area else 960
        self.window.set_default_size(width, width * 9 // 16 + (0 if APP else 50))
        self.window.connect("destroy", self.stop)
        self.window.connect("delete-event", self.request_stop)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(frame)
        bar = Gtk.Box(spacing=10, border_width=8)
        self.spinner = Gtk.Spinner()
        self.spinner.start()
        bar.pack_start(self.spinner, False, False, 0)
        self.status = Gtk.Label(label="Starting KVM with shared Home…", xalign=0, wrap=True)
        bar.pack_start(self.status, True, True, 0)
        if SYSTEM:
            self.apps = Gtk.Button(label="Apps")
            self.apps.set_sensitive(False)
            self.bench = Gtk.Button(label="Benchmark", sensitive=False)
            self.bench.connect("clicked", self.measure)
            bar.pack_start(self.bench, False, False, 0)
            self.apps.connect("clicked", self.launch, b"apps\n")
            bar.pack_start(self.apps, False, False, 0)
            GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP, self.progress)
        self.tab = Gtk.Button(label="New tab", sensitive=False)
        self.tab.connect("clicked", self.launch, b"tab\n")
        bar.pack_start(self.tab, False, False, 0)
        self.shell = Gtk.Button(label="Terminal", sensitive=False)
        self.shell.set_tooltip_text("Open a terminal in the VM with access to your Cutefish Home")
        self.shell.connect("clicked", self.launch, b"terminal\n")
        bar.pack_start(self.shell, False, False, 0)
        stop = Gtk.Button(label="Stop session")
        stop.connect("clicked", lambda *_: self.window.close())
        bar.pack_end(stop, False, False, 0)
        if APP:
            # No nested desktop toolbar for individual applications. Wait
            # for the guest's compositor round trip before showing anything.
            GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP, self.progress)
        else:
            frame.pack_start(bar, False, False, 0)

        # GtkVnc handles the keyboard and transforms pointer coordinates when
        # scaling. Never accept remote window titles or sync either clipboard.
        self.display = GtkVnc.Display()
        self.display.set_force_size(False)
        self.display.set_scaling(True)
        self.display.set_keep_aspect_ratio(True)
        self.display.set_keyboard_grab(False)
        self.display.set_pointer_grab(False)
        self.display.set_pointer_local(True)
        self.display.connect("vnc-initialized", self.ready)
        self.display.connect("vnc-disconnected", self.failed)
        self.display.connect("vnc-auth-credential", self.failed)
        frame.pack_start(self.display, True, True, 0)
        self.result = None
        self.timer = None

    def measure(self, *_):
        self.bench.set_sensitive(False)
        self.status.set_text("Measuring performance…")
        self.launch(None, b"bench\n")

    def compare(self, line):
        try:
            data = json.loads(line)
            api = runpy.run_path("/tmp/kvm_bench.py")
            result = api["report"](api["measure"](), data["values"], data["boot"])
        except (OSError, ValueError, KeyError):
            result = "Couldn’t finish the comparison. Check Home storage and retry."
        GLib.idle_add(self.show_results, result)

    def show_results(self, result):
        self.status.set_text(os.getenv("LUMINUX_GRAPHICS_STATUS") or "Shared Home · Changes persist")
        self.bench.set_sensitive(True)
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, destroy_with_parent=True,
                                   buttons=Gtk.ButtonsType.CLOSE, text="Device benchmark")
        dialog.format_secondary_text(result)
        dialog.connect("response", lambda d, *_: d.destroy())
        dialog.show()
        return False

    def progress(self, _source, condition):
        if condition & GLib.IO_HUP:
            return False
        labels = {b"installing": "Installing Debian packages on the private disk…",
                  b"starting": "Starting systemd…", b"desktop": "Connecting to the Linux desktop…"}
        for line in os.read(0, 512).splitlines():
            if APP:
                if line == b"embedded":
                    self.window.show_all()
                    self.display.grab_focus()
                elif line == b"direct":
                    self.window.hide()
                    self.cancel_timeout()
                else:
                    continue
                # An app receives exactly one route for this display.
                return False
            if line.startswith(b"{"):
                threading.Thread(target=self.compare, args=(line,), daemon=True).start()
            if line == b"ready":
                self.apps.set_sensitive(True)
                self.bench.set_sensitive(True)
            if line in labels:
                self.status.set_text(labels[line])
        return True

    def cancel_timeout(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def ready(self, display):
        self.cancel_timeout()
        self.spinner.stop()
        self.spinner.hide()
        self.status.set_text(os.getenv("LUMINUX_GRAPHICS_STATUS") or "Shared Home · Changes persist")
        try:
            if stat.S_ISFIFO(os.fstat(1).st_mode):
                self.tab.set_sensitive(True)
                self.shell.set_sensitive(True)
        except OSError:
            pass
        display.grab_focus()

    def launch(self, _, command):
        # A raw Ctrl+T might change text in a focused terminal instead.
        self.display.grab_focus()
        try:
            if stat.S_ISFIFO(os.fstat(1).st_mode):
                os.write(1, command)
        except OSError:
            self.status.set_text("The guest controls are unavailable.")
            self.tab.set_sensitive(False)
            self.shell.set_sensitive(False)

    def present(self):
        self.window.present()
        self.display.grab_focus()
        return True

    def request_stop(self, *_):
        if APP:
            return False
        starting = self.spinner.get_visible()
        if starting and not SYSTEM:
            return False
        ask = Gtk.MessageDialog(transient_for=self.window, modal=True, destroy_with_parent=True,
                                text="Stop the KVM session?")
        ask.format_secondary_text("Stopping now may interrupt Debian package installation. Keep the workspace open until setup finishes if possible. A later start can retry interrupted setup." if starting else
                                  "Save open work. Installed apps and files on the workspace disk and in Home will be kept." if SYSTEM else
                                  "Changes saved in Home stay in Cutefish. Unsaved work, guest browser cookies "
                                  "and files outside Home will be lost.")
        ask.add_button("Keep working", Gtk.ResponseType.CANCEL)
        ask.add_button("Stop session", Gtk.ResponseType.ACCEPT)
        ask.set_default_response(Gtk.ResponseType.CANCEL)

        def response(dialog, choice):
            dialog.destroy()
            if choice == Gtk.ResponseType.ACCEPT:
                self.window.destroy()
            else:
                self.display.grab_focus()

        ask.connect("response", response)
        ask.show()
        return True

    def stop(self, *_):
        self.cancel_timeout()
        if self.result is None:
            self.result = 0
        Gtk.main_quit()

    def failed(self, *_):
        if self.result is None:
            self.result = 1
            self.window.destroy()

    def run(self, path, timeout=120):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(2)
            channel.connect(path)
            _, uid, _ = struct.unpack("iII", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.geteuid():
                return 1
            channel.setblocking(True)
            if not self.display.open_fd(channel.fileno()):
                return 1
            channel.detach()  # GVnc owns the connected file descriptor.
        if not APP:
            self.window.show_all()
        present = GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.present)
        self.timer = GLib.timeout_add_seconds(1200 if SYSTEM else timeout, self.failed)
        Gtk.main()
        GLib.source_remove(present)
        return self.result


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if len(sys.argv) != 2 or os.geteuid() == 0:
        sys.exit(64)
    try:
        sys.exit(Viewer().run(sys.argv[1]))
    except OSError:
        sys.exit(1)
