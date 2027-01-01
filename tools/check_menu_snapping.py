# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise native snap targets using the nested desktop's actual input stream."""
import json
import struct
import time


def check_snapping(tmp, runtime, point, click, frame, type_command, stream):
    # Read geometry and adjust the disposable guest's dock via its public
    # settings API. All moves and shortcuts come through the
    # normal Android display bridge, labwc and the inner Cutefish compositor.
    (tmp / "snaptest").write_text("""set -eu
dock() {
    env -u LD_LIBRARY_PATH dbus-send --session --print-reply --reply-timeout=3000 \\
        --dest=org.cutefish.Dock /Dock org.cutefish.Dock."$1" int32:"$2" >/dev/null
}
restore_defaults() {
    # The next test clones this user's home. Restore the defaults first.
    dock setVisibility 0 && dock setDirection 1 && dock setIconSize 54 && sleep .6 && touch /tmp/snapdone
}
trap restore_defaults EXIT
while [ ! -f /tmp/snapstop ]; do
    if [ -f /tmp/snapdock ]; then
        case "$(cat /tmp/snapdock)" in
            compact) dock setIconSize 40 ;;
            show) dock setVisibility 0 ;;
            always) dock setVisibility 1 ;;
            smart) dock setVisibility 2 ;;
            left) dock setDirection 0 ;;
            bottom) dock setDirection 1 ;;
            right) dock setDirection 2 ;;
            *) exit 1 ;;
        esac
        rm /tmp/snapdock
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
""")

    def configure_dock(mode):
        marker = tmp / "snapdock"
        stage = tmp / "snapdock.tmp"
        stage.write_text(mode)
        stage.replace(marker)
        until = time.monotonic() + 6
        while marker.exists():
            assert time.monotonic() < until, ("Dock setting did not change", mode)
            time.sleep(.05)
        time.sleep(.85)

    def check_dock(image, label, shown, edge="bottom"):
        # The dock's opaque icon artwork has thousands of bright pixels in
        # this band at both tested icon sizes. The sea wallpaper and dark
        # Terminal do not. Leave an indeterminate range for partial slides.
        band = image.crop({"bottom": (360, image.height - 64, 920, image.height - 18),
                           "left": (18, 95, 64, 655),
                           "right": (image.width - 64, 95, image.width - 18, 655)}[edge])
        bright = sum(min(pixel[:3]) > 225 for pixel in band.getdata())
        print("Cutefish dock", runtime, label, "shown" if shown else "hidden", bright, flush=True)
        assert (bright > 2500 if shown else bright < 750), ("Dock visibility mismatch", label, bright)

    def windows(include_hidden=False):
        reply = tmp / "snap.json"
        reply.unlink(missing_ok=True)
        (tmp / "snapquery").touch()
        end = time.monotonic() + 8
        while not reply.is_file():
            if (tmp / "snapdone").exists() or time.monotonic() >= end:
                error = tmp / "snap.error"
                raise AssertionError(("Missing window geometry", error.read_text()[:200] if error.exists() else ""))
            time.sleep(.05)
        return [w for w in json.loads(reply.read_text()) if (include_hidden or w["visible"]) and not w["popup"]]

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

    def observe(label, dock_shown=None):
        if dock_shown is not None:
            point(630, 355)  # Leave the reveal strip before waiting for the slide.
        image = capture(label)
        if dock_shown is not None:
            check_dock(image, label, dock_shown)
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

    def check_auto_hide(mode):
        configure_dock(mode)
        full = height - top
        smart = mode == "smart"
        current = observe(mode + "-normal", smart)
        assert current["state"] == "normal" and current["bounds"] == original["bounds"]
        for name, x, y, state, bounds in (
            ("left", 2, height // 2, "primary-snapped", [0, top, half, full]),
            ("right", width - 3, height // 2, "secondary-snapped", [half, top, width - half, full]),
            ("maximize", width // 2, 2, "maximized", [0, top, width, full]),
        ):
            label = mode + "-" + name
            drag(current, x, y, label if name == "maximize" else None)
            current = observe(label, False)
            assert current["state"] == state and current["bounds"] == bounds, (label, current)

        for name, number, east, south in corners:
            label = mode + "-" + name
            shown = smart and not south
            available = usable if shown else full
            drag(current, width - 3 if east else 2, height - 3 if south else 2, label)
            current = observe(label, shown)
            assert current["state"] == name + "-snapped"
            assert current["bounds"] == quadrant(east, south, available), (label, current)
            if name == "bottom-right":
                # Reveal the actual dock over a tiled window. Neither edge
                # motion nor the hide animation should move that window.
                point(702, height - 1)
                shown_image = capture(mode + "-reveal", 702, height - 1)
                check_dock(shown_image, mode + "-reveal", True)
                revealed = active()
                assert revealed["id"] == current["id"] and revealed["bounds"] == current["bounds"]
                assert observe(mode + "-rehide", False)["bounds"] == current["bounds"]
            chord(number)
            current = observe(label + "-restore", smart)
            assert current["state"] == "normal" and current["bounds"] == original["bounds"]
        print("Verified dock mode", runtime, mode, "halves, maximize, corners, reveal and restore", flush=True)

    def quadrant(east, south, available):
        return [half if east else 0, top + (available // 2 if south else 0),
                width - half if east else half, available - available // 2 if south else available // 2]

    def check_side_docks():
        # Move the real dock while the same top corner remains occupied.
        # Only the edge next to the window should yield.
        for side, other, number in (("left", "right", "7"), ("right", "left", "9")):
            configure_dock(side)
            chord(number)
            label = "smart-" + side + "-attached"
            check_dock(capture(label), label, False, side)
            attached = active()
            assert attached["state"] == "top-" + side + "-snapped"
            assert attached["bounds"] == quadrant(side == "right", False, height - top)
            configure_dock(other)
            label = "smart-" + other + "-opposite"
            check_dock(capture(label), label, True, other)
            opposite = active()
            assert opposite["id"] == attached["id"] and opposite["state"] == attached["state"]
            x, y, w, h = opposite["bounds"]
            assert (x == 0 if side == "left" else x + w == width) and 0 < w < half
            assert y == top and h == (height - top) // 2
            print("Verified side dock", runtime, side, attached["bounds"], opposite["bounds"], flush=True)
            chord(number)
            assert observe(label + "-restore")["bounds"] == original["bounds"]
        configure_dock("bottom")

    corners = (("top-left", "7", False, False), ("top-right", "9", True, False),
               ("bottom-left", "1", False, True), ("bottom-right", "3", True, True))
    type_command("sh /tmp/snaptest")
    try:
        original = active()
        assert original["state"] == "normal", original["state"]
        image = capture("original")
        width, height = image.size
        # Terminal asks for 400x300. With the default 54 px dock icons
        # only 298 px are available in a quarter on this 720p output.
        drag(original, 2, 2, "minimum")
        limited = observe("minimum", True)
        assert limited["state"] == "primary-snapped" and limited["bounds"] == [0, 32, 640, 596]
        print("Verified Terminal minimum height fallback", runtime, flush=True)
        # Smart Hide must account for the space the bottom target will
        # reclaim before applying the 300 px minimum. Compare the keyboard
        # target while expanded with a drag from an ordinary window.
        configure_dock("smart")
        expanded = observe("smart-existing-half", False)
        assert expanded["state"] == "primary-snapped" and expanded["bounds"] == [0, 32, 640, 688]
        chord("1")
        assert observe("smart-default-keyboard", False)["bounds"] == [0, 376, 640, 344]
        chord("1")
        assert observe("smart-default-start", True)["state"] == "normal"
        drag(active(), 2, height - 3, "smart-default")
        fitting = observe("smart-default", False)
        assert fitting["state"] == "bottom-left-snapped" and fitting["bounds"] == [0, 376, 640, 344]
        click(47, fitting["bounds"][1] + 18)
        check_dock(capture("smart-minimized"), "smart-minimized", True)
        hidden = next(w for w in windows(include_hidden=True) if w["id"] == original["id"])
        assert hidden["state"] == "minimized"
        mx, my, mw, mh = hidden["minimizedGeometry"]
        assert mw > 0 and mh > 0
        click(mx + mw // 2, my + mh // 2)
        resumed = observe("smart-resumed", False)
        assert resumed["state"] == fitting["state"] and resumed["bounds"] == fitting["bounds"]
        chord("1")
        assert observe("smart-default-restored", True)["bounds"] == original["bounds"]
        configure_dock("show")
        configure_dock("compact")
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
        for name, number, east, south in corners:
            target = quadrant(east, south, usable)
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
        check_auto_hide("smart")
        check_side_docks()
        check_auto_hide("always")
        configure_dock("show")

        # Exercise all four slots concurrently. Keep the original shell
        # available to answer read-only geometry queries throughout.
        clients = []
        for i, (_, number, _, _) in enumerate(corners):
            if i:
                (tmp / "snapnew").touch()
                limit = time.monotonic() + 12
                while not any(w["active"] and w["id"] not in clients and
                              "terminal" in w["appId"].lower() for w in windows()):
                    assert time.monotonic() < limit, "A new Terminal failed to take focus"
                    time.sleep(.25)
                time.sleep(.6)
            clients.append(active()["id"])
            chord(number)
            if i:
                time.sleep(.6)
                type_command(("cat /etc/os-release", "ls /usr/share/applications", "uname -m")[i - 1])
            else:
                time.sleep(.85)
        for mode in (None, "smart", "show", "always"):
            if mode:
                configure_dock(mode)
            label = (mode + "-" if mode else "") + "four-windows"
            shown = mode in (None, "show")
            check_dock(capture(label), label, shown)
            desired = {ident: quadrant(east, south, usable if shown else height - top)
                       for ident, (_, _, east, south) in zip(clients, corners)}
            actual = {w["id"]: w["bounds"] for w in windows() if w["id"] in clients}
            assert len(desired) == 4 and actual == desired, (label, actual, desired)
            print("Verified four concurrent Terminal windows", runtime, label, actual, flush=True)
    finally:
        (tmp / "snapstop").touch()
        until = time.monotonic() + 5
        while not (tmp / "snapdone").exists() and time.monotonic() < until:
            time.sleep(.1)
        assert (tmp / "snapdone").exists(), "The guest dock settings were not restored"
