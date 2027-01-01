# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise native snap targets using the nested desktop's actual input stream."""
import json
import struct
import time


def check_snapping(tmp, runtime, point, _click, frame, type_command, stream):
    # Read geometry and adjust the disposable guest's dock via its public
    # settings API. All moves and shortcuts come through the
    # normal Android display bridge, labwc and the inner Cutefish compositor.
    (tmp / "snaptest").write_text("""set -eu
trap 'touch /tmp/snapdone' EXIT
while [ ! -f /tmp/snapstop ]; do
    if [ -f /tmp/small-dock ]; then
        env -u LD_LIBRARY_PATH dbus-send --session --print-reply --reply-timeout=3000 \\
            --dest=org.cutefish.Dock /Dock org.cutefish.Dock.setIconSize int32:40
        rm /tmp/small-dock
    fi
    if [ -f /tmp/snapnew ]; then
        rm /tmp/snapnew
        cutefish-terminal </dev/null >/dev/null 2>&1 &
    fi
    if [ -f /tmp/snapquery ]; then
        rm /tmp/snapquery
        env -u LD_LIBRARY_PATH dbus-send --session --print-reply=literal --reply-timeout=3000 \\
            --dest=org.cutefish.WindowDebug1 /org/cutefish/WindowDebug1 \\
            org.cutefish.WindowDebug1.ListWindows >/tmp/snap.tmp 2>/tmp/snap.error
        mv /tmp/snap.tmp /tmp/snap.json
    fi
    sleep .1
done
# The next test clones this user's home. Restore the default first.
env -u LD_LIBRARY_PATH dbus-send --session --print-reply --reply-timeout=3000 \\
    --dest=org.cutefish.Dock /Dock org.cutefish.Dock.setIconSize int32:54
sleep .6
""")

    def windows():
        reply = tmp / "snap.json"
        reply.unlink(missing_ok=True)
        (tmp / "snapquery").touch()
        end = time.monotonic() + 8
        while not reply.is_file():
            if (tmp / "snapdone").exists() or time.monotonic() >= end:
                error = tmp / "snap.error"
                raise AssertionError(("Missing window geometry", error.read_text()[:200] if error.exists() else ""))
            time.sleep(.05)
        return [w for w in json.loads(reply.read_text()) if w["visible"] and not w["popup"]]

    def active():
        shown = [w for w in windows() if w["active"]]
        assert len(shown) == 1 and "terminal" in shown[0]["appId"].lower(), (
            "Lost Terminal focus", [(w["appId"], w["state"]) for w in shown])
        return shown[0]

    def capture(label, px=634, py=355, down=0):
        time.sleep(.45)
        # Return both display credits before taking the settled frame.
        for i in range(3):
            point(px + i, py, down)
            image = frame()
        image.save(tmp / f"wayland-menu-snap-{label}.png")
        return image

    def observe(label):
        image = capture(label)
        window = active()
        assert window["id"] == original["id"], "Snap changed the active Terminal window"
        x, y, width, height = window["bounds"]
        print("Cutefish snap", runtime, label, window["state"], window["bounds"], flush=True)
        # The Terminal in this fixture has a dark, translucent background.
        # Require actual client content inside the reported bounds.
        body = image.crop((x + 24, y + 54, x + width - 24, y + height - 24)).convert("L")
        assert sum(body.histogram()[:95]) > body.width * body.height * .75, "Missing Terminal content"
        return window

    def chord(number):
        codes = (0xffeb, 0xffe9, ord(number))  # Super, Alt, number row
        for pressed, keys in ((1, codes), (0, reversed(codes))):
            for key in keys:
                stream.sendall(struct.pack(">BBHI", 4, pressed, 0, key))
                time.sleep(.065)

    def drag(window, x, y, preview=None):
        left, top, width, _ = window["bounds"]
        tx, ty = left + width * 2 // 3, top + 18
        point(tx, ty)
        point(tx, ty, 1)
        try:
            point(tx + 15, ty + 15, 1)
            point((tx + x) // 2, (ty + y) // 2, 1)
            point(x, y, 1)
            if preview:
                capture(preview + "-preview", min(x, image.width - 5), y, 1)
        finally:
            point(x, y)

    type_command("sh /tmp/snaptest")
    try:
        original = active()
        assert original["state"] == "normal", original["state"]
        image = capture("original")
        width, height = image.size
        # Terminal asks for 400x300. With the default 54 px dock icons
        # only 298 px are available in a quarter on this 720p output.
        drag(original, 2, 2, "minimum")
        limited = observe("minimum")
        assert limited["state"] == "primary-snapped" and limited["bounds"] == [0, 32, 640, 596]
        print("Verified Terminal minimum height fallback", runtime, flush=True)
        marker = tmp / "small-dock"
        marker.touch()
        until = time.monotonic() + 6
        while marker.exists():
            assert time.monotonic() < until, "Dock size did not change"
            time.sleep(.05)
        time.sleep(.85)
        # The existing side targets give an independent work-area reference
        # that includes the configured menu and dock reservations.
        drag(active(), 2, height // 2)
        left = observe("left")
        assert left["state"] == "primary-snapped"
        x, top, half, usable = left["bounds"]
        assert x == 0 and half == width // 2 and 0 < top < height // 4
        assert 600 <= usable <= height - top
        drag(left, width - 3, height // 2)
        right = observe("right")
        assert right["state"] == "secondary-snapped"
        assert right["bounds"] == [half, top, width - half, usable]

        # Dwell at top center for maximize. Corners use the same drag
        # duration so a late maximize timer cannot supersede a quarter.
        drag(right, width // 2, 2, "top-center")
        current = observe("top-center")
        assert current["state"] == "maximized" and current["bounds"] == [0, top, width, usable]
        for name, number, east, south in (("top-left", "7", False, False),
                                          ("top-right", "9", True, False),
                                          ("bottom-left", "1", False, True),
                                          ("bottom-right", "3", True, True)):
            target = [half if east else 0, top + (usable // 2 if south else 0),
                      width - half if east else half, usable - usable // 2 if south else usable // 2]
            drag(current, width - 3 if east else 2, height - 3 if south else 2, name)
            snapped = observe(name)
            assert snapped["bounds"] == target, ("Wrong drag target", name, snapped["bounds"], target)
            chord(number)
            restored = observe(name + "-restore")
            assert restored["state"] == "normal" and restored["bounds"] == original["bounds"], (
                "Restore lost the original bounds", restored["bounds"], original["bounds"])
            chord(number)
            current = observe(name + "-keyboard")
            assert current["state"] == snapped["state"] and current["bounds"] == target
        chord("3")
        assert observe("restored")["bounds"] == original["bounds"]
        print("Verified Terminal half and quarter snaps, maximize, keyboard and drag, and restore", runtime, flush=True)

        # Exercise all four slots concurrently. Keep the original shell
        # available to answer read-only geometry queries throughout.
        expected = {}
        for i, number in enumerate("7913"):
            if i:
                (tmp / "snapnew").touch()
                limit = time.monotonic() + 12
                while not any(w["active"] and w["id"] not in expected and
                              "terminal" in w["appId"].lower() for w in windows()):
                    assert time.monotonic() < limit, "A new Terminal failed to take focus"
                    time.sleep(.25)
                time.sleep(.6)
            ident = active()["id"]
            chord(number)
            expected[ident] = [half if i % 2 else 0, top + usable // 2 if i >= 2 else top,
                               width - half if i % 2 else half, usable - usable // 2 if i >= 2 else usable // 2]
            if i:
                time.sleep(.6)
                type_command(("cat /etc/os-release", "ls /usr/share/applications", "uname -m")[i - 1])
            else:
                time.sleep(.85)
        capture("four-windows")
        actual = {w["id"]: w["bounds"] for w in windows() if w["id"] in expected}
        assert len(expected) == 4 and actual == expected, (actual, expected)
        print("Verified four concurrent Terminal windows", runtime, actual, flush=True)
    finally:
        (tmp / "snapstop").touch()
        until = time.monotonic() + 5
        while not (tmp / "snapdone").exists() and time.monotonic() < until:
            time.sleep(.1)
