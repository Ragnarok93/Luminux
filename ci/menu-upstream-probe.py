#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Side-by-side GTK exporter tests. Only run on isolated CI buses/displays."""
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib

MODULES = {
    "debian": Path("/usr/lib/aarch64-linux-gnu/gtk-3.0/modules/libappmenu-gtk-module.so"),
    "upstream": Path("/work/module/src/gtk-3.0/libappmenu-gtk-module.so"),
}
REGISTRAR = "com.canonical.AppMenu.Registrar"


def poll(check, seconds=4):
    loop = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while loop.pending():
            loop.iteration(False)
        value = check()
        if value:
            return value
        time.sleep(.06)
    return None


def local_menu(pid):
    """One read-only AT-SPI snapshot. Existence alone does not imply visibility."""
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        try:
            app = desktop.get_child_at_index(i)
            if not app or app.get_process_id() != pid:
                continue
            queue = deque([app])
            for _ in range(150):
                if not queue:
                    break
                item = queue.popleft()
                if not item:
                    continue
                if item.get_role() == Atspi.Role.MENU_BAR:
                    rect = item.get_extents(Atspi.CoordType.WINDOW)
                    return dict(showing=item.get_state_set().contains(Atspi.StateType.SHOWING),
                                width=rect.width, height=rect.height)
                queue.extend(item.get_child_at_index(j) for j in range(min(item.get_child_count(), 40)))
        except GLib.Error:
            continue
    return None


def wayland_paths(trace):
    # gtk_surface1.set_dbus_properties(application, appmenu, menubar, window, app, bus).
    # GTK shell does not advertise an extra "_UNITY_OBJECT_PATH" field.
    for call in re.findall(r"\.set_dbus_properties\((.*?)\)", trace):
        fields = [s.strip().strip('"') for s in call.split(",")]
        if len(fields) == 6 and fields[2].startswith("/") and fields[5].startswith(":"):
            return fields[5], fields[2], fields[2], fields[3]


def x11_window(pid):
    cmd = ["xdotool", "search", "--onlyvisible", "--pid", str(pid)]
    return subprocess.run(cmd, text=True, capture_output=True, timeout=2).stdout.split()


def x11_paths(windows):
    for window in windows:
        data = subprocess.check_output(["xprop", "-id", window, "_GTK_UNIQUE_BUS_NAME",
                                        "_GTK_MENUBAR_OBJECT_PATH", "_UNITY_OBJECT_PATH"],
                                       timeout=2, text=True)
        values = re.findall(r'= "([^"]+)"', data)
        if len(values) == 3:
            return *values, None


def find_quit(menu, subscriptions):
    """Load actual sections lazily, following only File → Quit."""
    # A GDBusMenuModel subscribes on first access and unsubscribes on
    # finalization. Keep each linked model alive across event-loop turns.
    subscriptions.add(menu)
    for i in range(menu.get_n_items()):
        section = menu.get_item_link(i, "section")
        if section:
            result = find_quit(section, subscriptions)
            if result:
                return result
        label = menu.get_item_attribute_value(i, "label", None)
        if label:
            name = label.unpack().replace("_", "").casefold()
            if name == "file":
                submenu = menu.get_item_link(i, "submenu")
                if submenu:
                    return find_quit(submenu, subscriptions)
            if name == "quit":
                action = menu.get_item_attribute_value(i, "action", None)
                if action:
                    return action.unpack()


def activate(bus, proc, paths, result):
    service, model, actions, window = paths
    # The service must belong to this exact test process.
    owner, = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                           "GetConnectionUnixProcessID", GLib.Variant("(s)", (service,)),
                           None, 0, 2000, None).unpack()
    assert owner == proc.pid
    menu = Gio.DBusMenuModel.get(bus, service, model)
    group = Gio.DBusActionGroup.get(bus, service, actions)
    group.list_actions()
    subscriptions = set()
    action = poll(lambda: find_quit(menu, subscriptions))
    result.update(items=menu.get_n_items(), actions=len(group.list_actions()), command=action)
    if not action or not action.startswith("unity."):
        return
    key = action.removeprefix("unity.")
    if window and window.startswith("/"):
        # Compare the advertised GTK window group's actual actions with the
        # legacy unity.* group co-exported on the menubar path.
        other = Gio.DBusActionGroup.get(bus, service, window)
        result["onWindowPath"] = bool(poll(lambda: other.has_action(key), .5))
    if poll(lambda: group.has_action(key) and group.get_action_enabled(key), 1):
        assert proc.poll() is None
        group.activate_action(key, None)
        bus.flush_sync(None)
        result["activated"] = bool(poll(lambda: proc.poll() == 0))


def probe(bus, display, build, registered):
    wl = os.environ["GDK_BACKEND"] == "wayland"
    module = MODULES[build]
    env = dict(os.environ, GTK_MODULES=str(module), LC_ALL="C.UTF-8", WAYLAND_DEBUG="client")
    if build == "debian":
        env.pop("LD_LIBRARY_PATH", None)  # Never mix the two parser builds.
        parser = Path("/usr/lib/aarch64-linux-gnu/libappmenu-gtk3-parser.so.0")
    else:
        env["LD_LIBRARY_PATH"] = "/work/module/lib:/usr/local/lib"
        parser = Path("/work/module/lib/libappmenu-gtk3-parser.so.0")
    result = dict(display=display, build=build, registrar=registered, exported=False,
                  activated=False, items=0, actions=0)
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        doc = folder / "test.txt"
        doc.write_text("Unmodified disposable document\n")
        trace = folder / "geany.log"
        with trace.open("wb") as output:
            proc = subprocess.Popen(["geany", "-i", "-s", "-p", "-c", scratch, doc],
                                    env=env, stderr=output, stdin=subprocess.DEVNULL)
        try:
            def read():
                return trace.read_text(errors="replace")
            assert poll(lambda: ".attach(wl_buffer" in read() if wl else x11_window(proc.pid), 8), \
                "Geany did not map"
            maps = Path(f"/proc/{proc.pid}/maps").read_text()
            assert str(module.resolve()) in maps, "Exporter was not loaded"
            assert str(parser.resolve()) in maps, "Unexpected parser build"
            time.sleep(.5)
            result["localBar"] = poll(lambda: local_menu(proc.pid), 1.5)
            paths = wayland_paths(read()) if wl else x11_paths(x11_window(proc.pid))
            result["advertised"] = paths
            if paths:
                activate(bus, proc, paths, result)
                result["exported"] = result["items"] > 0
            # No compatible protocol is a valid observation on stock labwc.
            # Require working exports on X11 as a positive transport control.
            assert result["activated"] or proc.poll() is None, "Geany crashed"
            if not wl:
                assert result["exported"] and result["activated"], "X11 File → Quit failed"
            if display == "mutter" and build == "upstream":
                assert result["exported"] and result["activated"], "Wayland File → Quit failed"
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            print("GTK comparison", json.dumps(result, sort_keys=True), flush=True)
            for line in read().splitlines():
                if any(key in line for key in ("CRITICAL", "WARNING", "Failed to load module", "set_dbus_properties")):
                    print(line[:300], flush=True)


def main(display):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    def present():
        return bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                             "NameHasOwner", GLib.Variant("(s)", (REGISTRAR,)), None, 0, 2000, None).unpack()[0]
    errors = []
    assert not present(), "Unexpected registrar in isolated test session"
    for registered in (False, True):
        registrar = None
        if registered:
            registrar = subprocess.Popen(["/usr/libexec/vala-panel/appmenu-registrar", "--reference"])
        try:
            for build in MODULES:
                try:
                    assert poll(lambda: present() == registered), "Wrong registrar state"
                    probe(bus, display, build, registered)
                except Exception as error:
                    errors.append((display, build, registered, repr(error)))
                    print("GTK failure", errors[-1], flush=True)
        finally:
            if registrar and registrar.poll() is None:
                registrar.terminate()
                registrar.wait(timeout=3)
    assert not errors, errors


if __name__ == "__main__":
    main(sys.argv[1])
