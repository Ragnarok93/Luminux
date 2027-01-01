# SPDX-License-Identifier: GPL-3.0-or-later
"""Activate a real Qt DBusMenu action from Cutefish, through the desktop."""
import re
import time


def window_origin(image):
    # The default Debian clients have a light content surface against
    # Cutefish's dark wallpaper at the left of this 1280 x 720 test output.
    y = next((p for p in range(33, 98) if min(image.getpixel((412, p))[:3]) > 235), None)
    assert y is not None, "The Qt window's top edge was not visible"
    x = next((p for p in range(125, 474) if min(image.getpixel((p, y + 31))[:3]) > 235), None)
    assert x is not None, "The Qt window's left edge was not visible"
    return x, y


def check_local(name, tmp, runtime, point, click, frame, keys, capture, wire):
    initial = wire()
    image = capture(name)
    x, y = window_origin(image)
    click(x + 17, y + 46)
    capture(name + "-file")
    result = wire()
    assert result.count(b".get_popup(") > initial.count(b".get_popup("), "Local Qt File menu did not open"
    assert b".set_address(" not in result and b"qt-timeout" not in result, "Export during opt-out"
    keys(0xff1b)
    if name == "tea-local":
        # A SIGTERM leaves TEA's QSharedMemory single-instance marker
        # behind. Let TEA close its own clean document and detach first.
        time.sleep(.35)
        keys(0xffe3, ord("q"))
        exited = tmp / "menutest/tea-local.exit"
        deadline = time.monotonic() + 5
        while not exited.exists() and time.monotonic() < deadline:
            time.sleep(.1)
        assert exited.is_file() and exited.read_text() == "0", "TEA did not exit cleanly"
    print("Verified immediate local Qt menu with integration off", name, runtime, flush=True)


def toolbar_offset(local, integrated):
    # Match real toolbar pixels with and without the client menu row.
    # No offset means the menu consumed the original layout space.
    from PIL import ImageChops

    def toolbar(image, delta):
        x, y = window_origin(image)
        return image.crop((x + 6, y + 40 + delta, x + 314, y + 59 + delta))

    current = toolbar(integrated, 0)
    errors = []
    for dy in range(34):
        delta = ImageChops.difference(current, toolbar(local, dy)).convert("L")
        errors.append(sum(delta.histogram()[30:]))
    shift = errors.index(min(errors))
    assert shift >= 12 and errors[shift] * 2 < errors[0], ("No reclaimed Qt menu space", shift, errors)
    return shift


def check_qt(name, tmp, runtime, point, click, frame, keys, capture, wire):
    from PIL import Image, ImageChops

    initial = wire()
    assert b".set_address(" in initial, f"No Qt {name} surface association"
    assert b"qt-imported" in initial, f"Cutefish did not confirm the {name} DBusMenu"
    image = capture(name + "-focused")
    original = tmp / ("wayland-menu-" + name + "-local.png")
    assert original.is_file(), "Missing Qt local baseline"
    with Image.open(original) as local:
        shift = toolbar_offset(local, image)
    print("Qt toolbar moved up", name, shift, "pixels", flush=True)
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
