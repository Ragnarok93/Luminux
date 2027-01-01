# SPDX-License-Identifier: GPL-3.0-or-later
"""Click Geany's real File menu through the Luminux display transport."""
import struct
import time
from PIL import ImageChops


def check_geany(tmp, runtime, point, click, frame, type_command, s):
    # Geany is a publisher build from a reviewed, local Debian archive.
    # Both launches use its actual GTK 3 menu. No test menu is installed.
    (tmp / "geanytest").write_text("""set -eu
unset LD_LIBRARY_PATH
helper() { /usr/bin/python3 -I /tmp/menu_integration.py "$@"; }
helper list > /tmp/inventory
helper disable geany.desktop
run() {
  WAYLAND_DEBUG=client geany -i -s -p /tmp/document.txt 2>/tmp/geany-$1.trace &
  editor=$!
  while [ ! -f "/tmp/$1.close" ] && kill -0 "$editor" 2>/dev/null; do sleep .1; done
  kill "$editor" 2>/dev/null || true
  wait "$editor" || true
}
printf 'Luminux menu integration\\n' > /tmp/document.txt
run original
helper enable geany.desktop
stdbuf -oL dbus-monitor --session "type='method_call',interface='org.gtk.Actions'" >/tmp/geany-actions &
monitor=$!
sleep .4
run integrated
kill "$monitor" || true
touch /tmp/geanydone
""")
    def wait(condition, delay, why):
        end = time.monotonic() + delay
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(.1)
        raise AssertionError(why)

    def trace(name):
        path = tmp / ("geany-" + name + ".trace")
        return path.read_bytes() if path.exists() else b""

    def shot(name, x=615, y=422):
        time.sleep(.65)
        for i in range(4):
            point(x + i, y)
            image = frame()
        image.save(tmp / ("wayland-menu-" + name + ".png"))
        return image

    def sends(key):
        for state in (1, 0):
            s.sendall(struct.pack(">BBHI", 4, state, 0, key))
            time.sleep(.12)

    def changed(left, right, rect):
        return sum(ImageChops.difference(left.crop(rect), right.crop(rect)).convert("L").histogram()[20:])

    type_command("sh /tmp/geanytest")
    try:
        wait(lambda: b".attach(wl_buffer" in trace("original"), 35, "Geany did not map")
        original = shot("01-original")
        assert b"/org/luminux/Menu/" not in trace("original")
        (tmp / "original.close").touch()
        wait(lambda: b".attach(wl_buffer" in trace("integrated"), 25, "Geany did not reopen")
        start = time.monotonic()
        def imported():
            return any(p.read_text() == "imported" for p in (tmp / "w/luminux-menus").glob("*.event"))
        try:
            wait(imported, 10, "No confirmed GTK action tree")
        finally:
            integrated = shot("02-integrated")
        print("Geany import observed after first frame (s)", runtime, time.monotonic()-start, flush=True)
        assert b"/org/luminux/Menu/" in trace("integrated")
        assert changed(original, integrated, (44, 1, 750, 32)) > 150
        # Desktop title and menu items are separated by horizontal padding.
        spans = []
        for x in range(44, 710):
            if any(min(integrated.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
                if not spans or x - spans[-1][-1] > 10:
                    spans.append([])
                spans[-1].append(x)
        print("Geany menu label extents", [(r[0], r[-1]) for r in spans], flush=True)
        assert len(spans) >= 6
        x = (spans[1][0] + spans[1][-1]) // 2
        click(x, 16)
        popup = shot("03-file", x+35, 51)
        assert changed(integrated, popup, (x, 32, x+210, 365)) > 1100, "File did not expand"
        nested = shot("04-templates", x+42, 80)
        assert changed(popup, nested, (x+170, 37, x+630, 455)) > 700, "Templates did not expand"
        # Open is third, below a separator. Check both action delivery
        # and the new window in the editor's own Wayland connection.
        count = trace("integrated").count(b".get_toplevel(")
        click(x+45, 115)
        shot("05-open")
        wait(lambda: b"member=Activate" in (tmp/"geany-actions").read_bytes(), 4, "No GTK action")
        wait(lambda: trace("integrated").count(b".get_toplevel(") > count, 8,
             "Geany did not create its Open dialog")
        shot("05-dialog")
        sends(0xff1b)
        print("Verified native File > Open created the Geany dialog", runtime, flush=True)
    finally:
        for which in ("original", "integrated"):
            (tmp / (which+".close")).touch()
            for line in trace(which).splitlines():
                if any(k in line for k in (b"set_dbus_properties", b"WARNING", b"CRITICAL", b"Failed to load module")):
                    print(which, line[:300], flush=True)
        print("Module reports", [p.read_text() for p in (tmp/"w/luminux-menus").glob("*.event")], flush=True)
        wait((tmp/"geanydone").exists, 12, "Geany test did not finish")
        terminal = shot("06-terminal")
    assert changed(terminal, integrated, (44, 1, 750, 32)) > 150, "Stale Geany menu"
