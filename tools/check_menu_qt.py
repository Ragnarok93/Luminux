# SPDX-License-Identifier: GPL-3.0-or-later
"""Activate a real Qt DBusMenu action from Cutefish, through the desktop."""
import re
import time


def check_qt(name, tmp, runtime, point, click, frame, keys, capture, wire):
    from PIL import ImageChops

    initial = wire()
    assert b".set_address(" in initial, f"No Qt {name} surface association"
    assert b"qt-imported" in initial, f"Cutefish did not confirm the {name} DBusMenu"
    image = capture(name + "-focused")
    # Locate File after the application title, tolerating per-shell metrics.
    runs = []
    for x in range(44, 420):
        if any(min(image.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
            if not runs or x - runs[-1][-1] > 10:
                runs.append([])
            runs[-1].append(x)
    assert len(runs) >= 4, "No Qt global menu headings"
    x = (runs[1][0] + runs[1][-1]) // 2
    click(x, 16)
    time.sleep(.55)
    for dx in range(4):
        point(x + 40 + dx, 78)
        popup = frame()
    popup.save(tmp / ("wayland-menu-" + name + "-file.png"))
    assert sum(ImageChops.difference(image, popup).convert("L").histogram()[24:]) > 3000
    # Both Debian editors have Open in the second row. The desktop draws
    # this popup. No client-side QMenu should have opened in its place.
    assert wire().count(b".get_popup(") == initial.count(b".get_popup(")
    click(x + 43, 78)
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        if b".get_toplevel(" in wire()[len(initial):]:
            break
        time.sleep(.1)
    dialog = capture(name + "-open")
    result = wire()[len(initial):]
    assert b".get_toplevel(" in result and b".set_parent(" in result, "No Qt Open dialog"
    assert sum(ImageChops.difference(popup, dialog).convert("L").histogram()[24:]) > 4500
    # Qt's own DBusMenu logs identify the clicked action independently of
    # client pixels. Older builds may omit debug output entirely.
    events = [line for line in result.splitlines() if b"qt.qpa.menu:" in line and b"clicked" in line]
    if events or b"qt.qpa.menu:" in initial:
        assert any(re.search(rb"open", line.lower().replace(b"&", b"")) for line in events), events
    keys(0xff1b)
    restored = capture(name + "-restored")
    assert sum(ImageChops.difference(restored, dialog).convert("L").histogram()[24:]) > 4500
    print("Verified Qt global File > Open and dialog dismissal", name, runtime, events[:1], flush=True)
