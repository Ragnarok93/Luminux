# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive Cutefish Terminal's own menus in two windows of the same process."""
import re
import time


def check_terminal(tmp, runtime, point, click, frame, type_command, _socket):
    trace = tmp / "menu-terminal.trace"
    marks = tmp / "shellmarks"
    (tmp / "shellmark").write_text('printf "%s\\n" "$PPID" >>/tmp/shellmarks\n')
    item = rb"cutefish_menu_item_v1[@#](\d+)\."
    surface = rb"\.set_main_menu\(wl_surface[@#](\d+), cutefish_menu_v1[@#](\d+)"

    def wait(predicate, why):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.1)
        raise AssertionError(why)

    def capture(label, x=610, y=440):
        time.sleep(.5)
        for i in range(3):
            point(x + i, y)
            image = frame()
        image.save(tmp / ("wayland-menu-terminal-" + label + ".png"))
        return image

    def mark():
        count = len(marks.read_text().splitlines()) if marks.exists() else 0
        type_command("sh /tmp/shellmark")
        wait(lambda: marks.exists() and len(marks.read_text().splitlines()) > count,
             "The focused Terminal shell did not run its marker")
        return int(marks.read_text().splitlines()[-1])

    def commands(title):
        return re.findall(item + rb'set_title\("' + title + rb'"\)', trace.read_bytes())

    def choose(label, title, index, y):
        before = trace.stat().st_size
        click(x, 16)
        capture(label, x + 46, y)
        command = commands(title)[index]
        click(x + 46, y)
        expected = rb"cutefish_menu_item_v1[@#]" + command + rb"\.activated\("
        wait(lambda: re.search(expected, trace.read_bytes()[before:]),
             f"Wrong window or no native activation for {title!r}")
        time.sleep(.7)

    assert trace.is_file(), "Missing Cutefish Terminal protocol trace"
    original = mark()
    first = capture("initial")
    # The title and Shell are the first two label runs after the desktop glyph.
    runs = []
    for x in range(44, 450):
        if any(min(first.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
            if not runs or x - runs[-1][-1] > 10:
                runs.append([])
            runs[-1].append(x)
    assert len(runs) >= 4, "No native Terminal menu row"
    x = (runs[1][0] + runs[1][-1]) // 2
    first_surface = re.findall(surface, trace.read_bytes())[-1]
    choose("new-window", b"New Window", -1, 52)
    wait(lambda: len(set(re.findall(surface, trace.read_bytes()))) >= 2, "No second Terminal surface")
    second_surface = re.findall(surface, trace.read_bytes())[-1]
    assert all(a != b for a, b in zip(first_surface, second_surface)), "Shared window or menu object"
    second = mark()
    assert second != original
    choose("new-tab", b"New Tab", -1, 78)
    new_tab = mark()
    assert new_tab not in (original, second)
    # Four rows and three separators precede Close Tab. The dynamic
    # Close Other Tabs entry must become enabled when Shell opens again.
    choose("close-tab", b"Close Tab", -1, 192)
    dynamic = commands(b"Close Other Tabs")[-1]
    states = re.findall(rb"cutefish_menu_item_v1[@#]" + dynamic + rb"\.set_enabled\(([01])\)", trace.read_bytes())
    assert states[-2:] == [b"0", b"1"], ("Missing dynamic tab state", states)
    assert mark() == second, "Close Tab reached the wrong shell"
    type_command("exit")
    time.sleep(1)
    assert mark() == original, "Closing the second window failed to restore focus"
    capture("restored")
    print("Verified native Terminal window, tab, dynamic enabled state and return to the original shell",
          runtime, first_surface, second_surface, flush=True)
