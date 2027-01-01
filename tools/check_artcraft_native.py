# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a real, locally built editor in the nested Cutefish display."""
import re
import time
from PIL import ImageChops


def check_artcraft(tmp, runtime, point, click, frame, type_command, _socket, editor):
    assert re.fullmatch("[a-z]+craft", editor)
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

    def opens():
        return len(re.findall(rb"cutefish_menu_v1[@#][0-9]+\.will_open\(", trace()))

    type_command("sh /tmp/crafttest")
    try:
        await_event(lambda: mapped("original"), 105, "Publisher editor did not map")
        time.sleep(6)
        original = shot("01-original")
        assert b".set_main_menu(" not in trace("original")
        start = time.monotonic()
        (tmp / "craft-original.close").touch()
        await_event(lambda: mapped("integrated"), 180, "Source editor did not map")
        print(editor, runtime, "relaunch through first Wayland buffer, seconds", time.monotonic()-start, flush=True)
        time.sleep(7)
        integrated = shot("02-integrated")
        wire = trace()
        assert b".set_main_menu(" in wire and b'.set_title("File")' in wire, "Missing native menu"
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
        count = opens()
        click(x, 16)
        popup = shot("03-file", x + 40, 51)
        assert opens() > count and difference(integrated, popup, (x, 32, x+220, 365)) > 1100
        if editor == "photocraft":
            # New, New from Clipboard, Open, Open As, Open as Smart Object,
            # Open Recent. Measure through real will_open callbacks and pixels.
            count = opens()
            for y in (183, 198, 172, 213):
                point(x + 47, y)
                time.sleep(.65)
                if opens() > count:
                    break
            nested = shot("04-open-recent", x + 47, y)
            assert opens() > count and difference(popup, nested, (x+180, 45, x+770, 505)) > 750
        point(x + 40, 51)
        time.sleep(.5)
        previous = len(trace())
        click(x + 40, 51)
        command = rb"cutefish_menu_item_v1[@#]([0-9]+)\.activated\("
        await_event(lambda: re.search(command, trace()[previous:]), 12, "No File command delivered")
        obj = re.search(command, trace()[previous:]).group(1)
        titles = re.findall(rb'cutefish_menu_item_v1[@#]' + obj + rb'\.set_title\("([^"]*)"', trace()[:previous])
        assert titles, "Unknown command object"
        print("Cutefish File command delivered", editor, titles[-1], flush=True)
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
