# SPDX-License-Identifier: GPL-3.0-or-later
"""Click actual Cutefish window controls on the 1280 × 720 Wayland fixture."""
import json
from pathlib import Path
import re
import time


def faces(tmp):
    """Read reference faces rendered by the installed Cutefish toolkit."""
    from PIL import Image
    # Compare the central 14x14 region. This excludes drop shadow,
    # wallpaper, window radius and extra padding in application toolbars.
    sheet = tmp / "w/luminux-controls/current"
    text = (tmp / sheet.readlink().relative_to("/tmp") / "gtk3.css").read_text()
    for name in ("close", "minimize", "maximize", "restore"):
        path = re.search(r'file://(/tmp/[a-zA-Z0-9/-]+/' + name + r'\.png)', text)
        assert path, name
        ref = Image.open(tmp / Path(path[1]).relative_to("/tmp"))
        yield name, ref.convert("L").resize((32, 32)).crop((9, 9, 23, 23))


def windows(folder, name):
    result = folder / (name + ".windows")
    result.unlink(missing_ok=True)
    (folder / (name + ".query")).touch()
    end = time.monotonic() + 7
    while not result.is_file():
        if time.monotonic() > end:
            raise AssertionError("No window geometry from the compositor")
        time.sleep(.05)
    return json.loads(result.read_text())


def active_window(folder, name):
    active = [w for w in windows(folder, name) if w["active"]]
    assert len(active) == 1, (name, active)
    return active[0]


def centers(window):
    assert window["decorated"] and len(window["captionButtons"] or ()) == 3, window
    return [(x + w // 2, y + h // 2) for x, y, w, h in window["captionButtons"]]


def check_faces(image, tmp, name, runtime, window):
    from PIL import ImageChops, ImageStat
    refs = dict(faces(tmp))
    gray = image.convert("L")
    embedded = name in ("gnome", "gtk3-header")

    def distance(key, x, y):
        sample = gray.crop((x - 7, y - 7, x + 7, y + 7))
        if sample.getextrema()[0] > 160:
            return 255
        if embedded:
            # The same translucent plate blends onto gray Adwaita headers
            # and white libadwaita headers. Compare the shape using normalized
            # cross-correlation, independent of the underlying brightness.
            ref = refs[key]
            a, b = ImageStat.Stat(sample), ImageStat.Stat(ref)
            if min(a.stddev[0], b.stddev[0]) < 12:
                return 255
            am, bm = a.mean[0], b.mean[0]
            dot = sum((p - am) * (q - bm) for p, q in zip(sample.getdata(), ref.getdata()))
            similarity = dot / (a.count[0] * a.stddev[0] * b.stddev[0])
            return 100 * (1 - similarity)
        return ImageStat.Stat(ImageChops.difference(sample, refs[key])).mean[0]

    if not embedded:
        controls = centers(window)
        scores = [distance("close", *controls[0]), distance("minimize", *controls[1]),
                  min(distance(k, *controls[2]) for k in ("maximize", "restore"))]
        print("Cutefish button error", name, runtime, scores, flush=True)
        assert max(scores) < 20, (name, scores)
        return controls
    # GTK keeps a single header with its own hit targets and our artwork.
    assert not window["decorated"] and not window["captionButtons"], "Duplicate GTK frame"
    left, top, width, _ = window["bounds"]
    px = gray.load()
    candidates = []
    for y in range(top + 9, top + 60):
        for x in range(left + 9, left + 85):
            if px[x, y] > 175 or px[x-6, y] < 216 or px[x+6, y] < 216:
                continue
            close = distance("close", x, y)
            if close < 20:
                candidates.append((close, x, y))
    print("Native glyph candidates", name, runtime, sorted(candidates)[:4], flush=True)
    for score, x, y in sorted(candidates)[:12]:
        dash, dx = min((distance("minimize", x + i, y), i) for i in range(23, 47))
        zoom, zx = min((distance(key, x + i, y), i) for i in range(46, 93) for key in ("maximize", "restore"))
        if dash < 18 and zoom < 20 and abs(dx * 2 - zx) <= 3:
            print("Verified Cutefish faces", name, runtime, x, y, dx, zx, flush=True)
            return [(x, y), (x+dx, y), (x+zx, y)]
    raise AssertionError(("Missing Cutefish header buttons", name))


def check_controls(name, runtime, folder, click, capture, keys, wire):
    def inspect(label, expected=None):
        image = capture(name + "-" + label)
        candidates = [w for w in windows(folder, name) if (w["id"] == client if expected else w["active"])]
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
        _, _, expand = centers(current)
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

    _, dash, _ = centers(current)
    click(*dash)
    minimized, _ = inspect("minimized", "minimized")
    if name == "firefox":
        requests = wire()[start:]
        for interaction in (b".set_maximized(", b".unset_maximized(", b".set_minimized("):
            assert interaction not in requests, ("Firefox still draws its own controls", interaction)
    # The dock reports the minimized icon's output-relative bounds.
    x, y, w, h = minimized["minimizedGeometry"]
    if w > 0 and h > 0 and 0 <= x + w // 2 < image.width and 0 <= y + h // 2 < image.height:
        click(x + w // 2, y + h // 2)
    else:
        keys(0xffe9, 0xff09)
    back, _ = inspect("reopened", first["state"])
    assert back["bounds"] == restored, "Unexpected bounds after returning from the dock"
    print("Verified browser maximize, restore, minimize and return", name, runtime, client, flush=True)
