# SPDX-License-Identifier: GPL-3.0-or-later
"""Click actual Cutefish window controls on the 1280 × 720 Wayland fixture."""
import json
import time


def faces(tmp):
    """Locate the actual neutral Cutefish glyphs within the top of the screen."""
    from PIL import Image
    from pathlib import Path
    # Compare the central 14x14 region. This excludes drop shadow,
    # wallpaper, window radius and extra padding in application toolbars.
    sheet = tmp / "w/luminux-controls/gtk.css"
    import re
    text = (tmp / sheet.readlink().relative_to("/tmp")).read_text()
    for name in ("close", "minimize", "maximize", "restore"):
        path = re.search(r'file://(/tmp/[a-zA-Z0-9/-]+/' + name + r'\.png)', text)
        assert path, name
        ref = Image.open(tmp / Path(path[1]).relative_to("/tmp"))
        yield name, ref.convert("L").resize((32, 32)).crop((9, 9, 23, 23))


def check_faces(image, tmp, name, runtime):
    from PIL import ImageChops, ImageStat
    refs = dict(faces(tmp))
    gray = image.convert("L")
    # Restrict the search to the area where the window title changed.
    # A dark pixel at the center of the close glyph seeds each candidate.
    px = gray.load()
    def distance(key, x, y):
        sample = gray.crop((x - 7, y - 7, x + 7, y + 7))
        return ImageStat.Stat(ImageChops.difference(sample, refs[key])).mean[0]
    candidates = []
    for y in range(44, 201):
        for x in range(10, 625):
            if px[x, y] > 175 or px[x-6, y] < 216 or px[x+6, y] < 216:
                continue
            close = distance("close", x, y)
            if close < 20:
                candidates.append((close, x, y))
    print("Native glyph candidates", name, runtime, sorted(candidates)[:4], flush=True)
    assert candidates, ("Missing Cutefish Close", name)
    for score, x, y in sorted(candidates)[:12]:
        dash, dx = min((distance("minimize", x + i, y), i) for i in range(23, 47))
        zoom, zx = min((distance(key, x + i, y), i) for i in range(46, 93) for key in ("maximize", "restore"))
        if dash < 18 and zoom < 20 and abs(dx * 2 - zx) <= 3:
            print("Verified Cutefish faces", name, runtime, x, y, dx, zx, flush=True)
            return
    raise AssertionError(("Missing Cutefish Minimize or Maximize", name))


def buttons(image, bounds):
    x, y = bounds[:2]
    return (x+46, y+18), (x+74, y+18)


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
