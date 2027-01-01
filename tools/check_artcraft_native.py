# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a real, locally built editor in the nested Cutefish display."""
import hashlib
import re
import sys
import time
from PIL import ImageChops


def pixels(image, rect, color):
    return sum(1 for p in image.crop(rect).convert("RGB").getdata()
               if max(abs(a - b) for a, b in zip(p, color)) <= 2)


def material_home(image):
    # New graph button and the Home window's close control.
    return (pixels(image, (182, 194, 337, 220), (0, 130, 150)) > 2700 and
            pixels(image, (1115, 93, 1142, 119), (223, 223, 223)) > 50)


def cpu_notice(image):
    """Recognize PhotoCraft's fallback sheet on the 1280×720 software fixture."""
    # Header, Retry GPU (hovered by the source test but not the Store test)
    # and Keep Using CPU. Never click based on a blue spot alone.
    return (pixels(image, (415, 240, 866, 273), (94, 94, 94)) > 10500 and
            any(pixels(image, (590, 410, 720, 440), (v, v, v)) > 1900 for v in (83, 98)) and
            pixels(image, (720, 405, 850, 445), (27, 119, 215)) > 2000)


def toolbar_offset(original, integrated, texture=False):
    # PhotoCraft's options bar + document tab, or TextureCraft's Assets
    # strip and filters. Dynamic previews aren't part of this comparison.
    left, top, right, bottom = (45, 103, 220, 204) if texture else (15, 101, 810, 159)
    original_strip = original.crop((left, top, right, bottom))
    def changed(dy):
        strip = integrated.crop((left, top-dy, right, bottom-dy))
        return sum(ImageChops.difference(original_strip, strip).convert("L").histogram()[12:])

    offset = min(range(41), key=changed)
    assert changed(offset) < (3200 if texture else 1000) and changed(0) > 5000, "Controls missing or unchanged"
    return offset


def file_rows(trace):
    """Read the actual File tree, including state changes and replaced objects."""
    menus, items = {}, {}
    root = None
    for match in re.finditer(
            rb"cutefish_(?:main_menu_manager|menu|menu_item)_v1[@#](\d+)\."
            rb"(create_menu|create_item|insert_item|set_main_menu|set_submenu|set_title|set_enabled)"
            rb"\(([^\n]*)\)\r?$", trace, re.MULTILINE):
        sender, method, args = match.groups()
        if method in (b"set_enabled", b"set_title"):
            items[sender][method] = args.strip(b'"')
            continue
        target = re.search(rb"cutefish_menu(?:_item)?_v1[@#](\d+)", args)[1]
        if method == b"create_menu":
            menus[target] = []
        elif method == b"create_item":
            items[target] = {}
        elif method == b"set_main_menu":
            root = target
        elif method == b"set_submenu":
            items[sender][method] = target
        else:
            menus[sender].insert(int(args.rsplit(b",", 1)[-1]), target)
    file_menu = next(items[i][b"set_submenu"] for i in menus[root] if items[i].get(b"set_title") == b"File")
    # The pinned toolkit's menu.cpp has 26 px rows, 12 px separators.
    y = 51
    rows = []
    for obj in menus[file_menu]:
        item = items[obj]
        if b"set_title" not in item:
            y += 12
            continue
        rows.append((obj, y, item[b"set_title"], item.get(b"set_submenu"), item[b"set_enabled"] == b"1"))
        y += 26
    return file_menu, rows


def check_recent(rows, opens, point, shot, difference, x, popup):
    """Verify PhotoCraft's nested menu on the wire and in the compositor frame."""
    _, center, _, recent, _ = next(row for row in rows if row[2] == b"Open Recent" and row[3] and row[4])
    count = opens(recent)
    for y in (center, center+10, center-10):
        point(x + 47, y)
        time.sleep(.65)
        if opens(recent) > count:
            break
    nested = shot("04-open-recent", x + 47, y)
    assert opens(recent) > count and difference(popup, nested, (x+180, 45, x+770, 505)) > 750


def check_artcraft(tmp, runtime, point, click, frame, type_command, _socket, editor):
    assert re.fullmatch("[a-z]+craft", editor)
    if "--artcraft-store" in sys.argv:
        from check_artcraft_store import check_install
        return check_install(tmp, runtime, point, click, frame, type_command, _socket, editor,
                             "--publisher-only" in sys.argv)
    # Use the production selector with an isolated preference directory, while
    # retaining the real Wayland trace (the normal crash monitor discards it).
    (tmp / "choose.py").write_text('''import os, runpy, sys
from pathlib import Path
key, mode = sys.argv[1:]
launcher = runpy.run_path("/tmp/artcraft_launch.py")
route, env = launcher["graphics"](key)
path = launcher["editor"](key, env)
print("Launch selection", path, route, flush=True)
assert path.startswith("/usr/bin/" if mode == "original" else "/opt/luminux-artcraft/")
if mode == "integrated" and key == "vectorcraft":
    import mmap
    fonts = Path(env["VECTORCRAFT_FONTS_DIR"])
    marker = b"vectorcraft-font-folder-id:" + (fonts / "id.txt").read_bytes().strip() + b":vectorcraft-packaged"
    with open(path, "rb") as binary, mmap.mmap(binary.fileno(), 0, access=mmap.ACCESS_READ) as data:
        assert data.find(marker) >= 0, "Editor fingerprint does not match installed VectorCraft fonts"
    print("Verified publisher font folder", flush=True)
if mode == "integrated" and key == "pdfcraft":
    import hashlib
    models = Path(env["PDFCRAFT_MODELS"])
    # PdfCraft 0.23.2 crates/ocr/src/ocrs.rs
    for name, digest in (("text-detection.onnx", "a917b23dbd9524b465df7e922641b3ff2981623df4ded5a0234004ef2fee7cfe"),
                         ("text-recognition.onnx", "86c145c2edb96c8caed5b1ebb8f44d706408922211451c309c625157dd6061c5")):
        with (models / name).open("rb") as file:
            assert hashlib.file_digest(file, "sha256").hexdigest() == digest, "Unexpected OCR model"
    print("Verified publisher OCR models", flush=True)
home = "/tmp/craft-" + mode
Path(home).mkdir()
env.update(WAYLAND_DEBUG="client", HOME=home, XDG_CONFIG_HOME=home + "/.config",
    XDG_DATA_HOME=home + "/.local/share", XDG_CACHE_HOME=home + "/.cache")
args = [path]
if key == "photocraft":
    args += ["--new-instance", "/tmp/artcraft-icons/photocraft.png"]
os.execve(path, args, env)
''')
    (tmp / "crafttest").write_text('''set -eu
unset LD_LIBRARY_PATH
key=''' + editor + '''
trap 'touch /tmp/craftdone' EXIT
run() {
  /usr/bin/python3 -I /tmp/menu_integration.py "$1" "ai.storyteller.$key.desktop"
  /usr/bin/python3 -I /tmp/choose.py "$key" "$2" >/tmp/craft-$2.log 2>&1 &
  pid=$!
  while [ ! -f "/tmp/craft-$2.close" ] && kill -0 "$pid" 2>/dev/null; do sleep .1; done
  kill "$pid" 2>/dev/null || :
  wait "$pid" || :
}
run disable original
run enable integrated
''')

    def trace(mode="integrated"):
        path = tmp / f"craft-{mode}.log"
        return path.read_bytes() if path.is_file() else b""

    def reported():
        prefix = hashlib.sha256(editor.encode()).hexdigest()
        folder = tmp / "w/luminux-menus"
        events = [path for path in folder.glob(prefix + "-*-*.event") if path.is_file()]
        return max(events, key=lambda p: p.stat().st_mtime_ns).read_text() if events else ""

    def await_event(check, seconds, message):
        end = time.monotonic() + seconds
        while not check():
            if (tmp / "craftdone").is_file() or time.monotonic() >= end:
                raise AssertionError(message)
            time.sleep(.25)

    def shot(label, x=625, y=426):
        for offset in range(4):
            point(x + offset, y)
            image = frame()
        image.save(tmp / f"wayland-{editor}-{label}.png")
        return image

    def difference(left, right, rect):
        delta = ImageChops.difference(left.crop(rect), right.crop(rect)).convert("L")
        return sum(delta.histogram()[20:])

    def mapped(mode):
        return b".attach(wl_buffer" in trace(mode)

    def opens(obj):
        return len(re.findall(rb"cutefish_menu_v1[@#]" + obj + rb"\.will_open\(", trace()))

    def editor_ready(mode, label):
        image = shot(label)
        if editor == "materialcraft" and material_home(image):
            image.save(tmp / f"wayland-{editor}-{label}-home.png")
            click(1129, 105)
            time.sleep(1.5)
            image = shot(label)
            assert not material_home(image), "MaterialCraft Home remained open"
        if editor != "photocraft" or not cpu_notice(image):
            return image
        image.save(tmp / f"wayland-{editor}-{label}-cpu-notice.png")
        if mode == "integrated":
            _, rows = file_rows(trace())
            assert any(not row[4] and row[2].startswith(b"New") for row in rows[:1]), \
                "File > New remained enabled under PhotoCraft's modal"
        click(783, 426)  # Keep Using CPU in this disposable profile.
        time.sleep(2)
        image = shot(label)
        assert not cpu_notice(image), "PhotoCraft's fallback sheet remained open"
        if mode == "integrated":
            await_event(lambda: file_rows(trace())[1][0][4], 12, "File > New stayed disabled")
            print("Verified File > New disabled for the CPU sheet and restored after dismissal", flush=True)
        return image

    type_command("sh /tmp/crafttest")
    try:
        await_event(lambda: mapped("original"), 105, "Publisher editor did not map")
        time.sleep(6)
        original = editor_ready("original", "01-original")
        assert b".set_main_menu(" not in trace("original")
        assert not reported().startswith("craft-"), "Publisher attributed a private menu"
        start = time.monotonic()
        (tmp / "craft-original.close").touch()
        await_event(lambda: mapped("integrated"), 180, "Source editor did not map")
        print(editor, runtime, "relaunch through first Wayland buffer, seconds", time.monotonic()-start, flush=True)
        time.sleep(7)
        integrated = editor_ready("integrated", "02-integrated")
        if editor == "photocraft":
            offset = toolbar_offset(original, integrated)
            print("PhotoCraft reclaimed menu height", runtime, offset, "px", flush=True)
            assert offset == 32, "The local menu row still occupies space"
        if editor == "texturecraft":
            offset = toolbar_offset(original, integrated, texture=True)
            print("TextureCraft reclaimed menu height", runtime, offset, "px", flush=True)
            assert 28 <= offset <= 36, "TextureCraft retained the local menu strip"
        wire = trace()
        assert b".set_main_menu(" in wire and b'.set_title("File")' in wire, "Missing native menu"
        assert reported() == "craft-exported", "Missing per-window report after the server round trip"
        assert b'.set_title("Edit")' in wire and b'.set_title("Help")' in wire
        assert difference(original, integrated, (44, 1, 750, 32)) > 150, "Global menu unchanged"
        # Find the actual label at the current font size. Application name
        # precedes File. The menu surface itself remains owned by Cutefish.
        groups = []
        for x in range(44, 755):
            if any(min(integrated.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
                if not groups or x - groups[-1][-1] > 10:
                    groups.append([])
                groups[-1].append(x)
        print("Menu extents", [(g[0], g[-1]) for g in groups], flush=True)
        assert len(groups) >= 5
        x = (groups[1][0] + groups[1][-1]) // 2
        file_menu, rows = file_rows(wire)
        print("File menu rows", rows[:10], flush=True)
        count = opens(file_menu)
        click(x, 16)
        popup = shot("03-file", x + 40, 51)
        assert opens(file_menu) > count and difference(integrated, popup, (x, 32, x+220, 365)) > 1100
        if editor == "photocraft":
            check_recent(rows, opens, point, shot, difference, x, popup)
        # FilmCraft's first row can be a submenu. Only activate a known
        # non-destructive command from the actual editor model.
        expected, y, title, _, _ = next(row for row in rows if row[4] and not row[3] and
                                        row[2].startswith((b"New", b"Open", b"Add Photos")))
        point(x + 40, y)
        time.sleep(.5)
        previous = len(trace())
        click(x + 40, y)
        command = rb"cutefish_menu_item_v1[@#]([0-9]+)\.activated\("
        await_event(lambda: re.search(command, trace()[previous:]), 12, "No File command delivered")
        obj = re.search(command, trace()[previous:]).group(1)
        titles = re.findall(rb'cutefish_menu_item_v1[@#]' + obj + rb'\.set_title\("([^"]*)"', trace()[:previous])
        assert titles and obj == expected and titles[-1] == title, "Wrong command object"
        print("Cutefish File command delivered", editor, titles[-1], flush=True)
        await_event(lambda: reported() == "craft-activated", 8, "Editor did not accept the current command")
        if editor == "photocraft":
            assert titles[-1].startswith(b"New")
        time.sleep(3)
        result = shot("05-command")
        assert difference(integrated, result, (240, 120, 1010, 620)) > 2000, "Editor did not respond"
    finally:
        for mode in ("original", "integrated"):
            (tmp / f"craft-{mode}.close").touch()
            data = trace(mode)
            print(editor, mode, data[:150], data[-600:], flush=True)
        await_event((tmp / "craftdone").exists, 12, "Editor did not exit")
        terminal = shot("06-terminal")
    assert difference(terminal, integrated, (44, 1, 750, 32)) > 150, "Stale editor menu"
