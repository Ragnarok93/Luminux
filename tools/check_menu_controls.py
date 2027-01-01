# SPDX-License-Identifier: GPL-3.0-or-later
"""Click actual client-side browser controls on the 1280 × 720 Wayland fixture."""
import json
import time


def glyphs(image, bounds):
    """Find the browser's dash and square inside the two ends of its tab strip."""
    x, y, width, _ = bounds
    pixels = image.convert("RGB").load()
    points = set()
    for left in (x, x + width - 130):
        for px in range(max(0, left), min(image.width, left + 130)):
            for py in range(max(0, y + 5), min(image.height, y + 35)):
                if max(pixels[px, py]) < 155:
                    points.add((px, py))

    while points:
        queue = [points.pop()]
        for px, py in queue:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    pair = (px + dx, py + dy)
                    if pair in points:
                        points.remove(pair)
                        queue.append(pair)
        columns, rows = zip(*queue)
        w, h = max(columns) - min(columns) + 1, max(rows) - min(rows) + 1
        if 5 <= w <= 14 and h <= 14:
            yield ((max(columns) + min(columns)) // 2, (max(rows) + min(rows)) // 2, w, h)


def buttons(image, bounds):
    icons = sorted(glyphs(image, bounds))
    # In both supported title layouts Minimize is immediately before
    # Maximize. The active window may instead show the Restore symbol.
    pairs = [((x, y), (sx, sy)) for x, y, w, h in icons if h <= 3 and w >= 6
             for sx, sy, sw, sh in icons if 24 <= sx - x <= 45 and abs(sy - y) <= 7
             and abs(sw - sh) <= 3 and sh >= 5]
    # Chromium draws Restore as two separate outlines offset by 3 px.
    # Both belong to the same button. Reject any other ambiguity.
    if len(pairs) == 2 and pairs[0][0] == pairs[1][0]:
        a, b = (p[1] for p in pairs)
        if max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 4:
            pairs = pairs[:1]
    assert len(pairs) == 1, ("Expected visible minimize and maximize buttons", bounds, icons)
    return pairs[0]


def check_controls(name, runtime, folder, click, capture, keys, wire):
    def windows():
        result = folder / (name + ".windows")
        result.unlink(missing_ok=True)
        (folder / (name + ".query")).touch()
        end = time.monotonic() + 7
        while not result.is_file():
            if time.monotonic() > end:
                raise AssertionError("No browser geometry from the compositor")
            time.sleep(.05)
        return json.loads(result.read_text())

    def inspect(label, expected=None):
        image = capture(name + "-" + label)
        candidates = [w for w in windows() if (w["id"] == client if expected else w["active"])]
        assert len(candidates) == 1, (label, candidates)
        window = candidates[0]
        print("Browser control", name, runtime, label, window["appId"], window["id"],
              window["state"], window["bounds"], flush=True)
        if expected:
            assert window["state"] == expected, (label, expected, window)
            assert window["active"] == (expected != "minimized"), (label, window)
        return window, image

    first, image = inspect("controls")
    client = first["id"]
    assert name in first["appId"].lower(), first
    assert first["state"] in ("normal", "maximized"), first
    second_state = "maximized" if first["state"] == "normal" else "normal"
    start = len(wire())
    current = first
    states = {first["state"]: first["bounds"]}
    for state in (second_state, first["state"]):
        _, expand = buttons(image, current["bounds"])
        click(*expand)
        current, image = inspect(state, state)
        states[state] = current["bounds"]
    # Cutefish deliberately insets a normal window that filled the entire
    # work area before maximization (WindowState::updateBoundsFromState).
    x, y, w, h = states["maximized"]
    assert states["normal"][2] <= w and states["normal"][3] <= h
    assert states["normal"] != states["maximized"], "Maximize did not resize the browser"
    restored = current["bounds"]
    if first["state"] == "normal" and first["bounds"] == states["maximized"]:
        assert restored == [x + 10, y + 10, w - 20, h - 20], restored
    else:
        assert restored == first["bounds"], "Browser did not recover its original bounds"

    dash, _ = buttons(image, current["bounds"])
    click(*dash)
    minimized, _ = inspect("minimized", "minimized")
    if name == "firefox":
        requests = wire()[start:]
        for interaction in (b".set_maximized(", b".unset_maximized(", b".set_minimized("):
            assert interaction in requests, (name, interaction)
    # The dock reports the minimized icon's output-relative bounds.
    x, y, w, h = minimized["minimizedGeometry"]
    if w > 0 and h > 0 and 0 <= x + w // 2 < image.width and 0 <= y + h // 2 < image.height:
        click(x + w // 2, y + h // 2)
    else:
        keys(0xffe9, 0xff09)
    back, _ = inspect("reopened", first["state"])
    assert back["bounds"] == restored, "Unexpected bounds after returning from the dock"
    print("Verified browser maximize, restore, minimize and return", name, runtime, client, flush=True)
