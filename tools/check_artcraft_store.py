# SPDX-License-Identifier: GPL-3.0-or-later
"""Use Cutefish's live App Store and package worker in a clean desktop per runtime."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import time

from PIL import ImageChops

from check_artcraft_native import cpu_notice, file_rows, material_home


def stage_download(directory, publisher_only):
    """Keep private candidate bytes in the job. Adapt only the feed's transport."""
    if publisher_only:
        return
    source = Path("app/src/main/assets/artcraft_delivery.py").read_text()
    remote = "https://github.com/Ragnarok93/Luminux/releases/download/"
    for original, local in ((remote + "artcraft-v1/catalog.json", "file:///tmp/artcraft_catalog.json"),
                            (remote, "file:///tmp/")):
        assert source.count('"' + original + '"') == 1
        source = source.replace('"' + original + '"', '"' + local + '"')
    (directory / "artcraft_delivery.py").write_text(source)
    for name in ("artcraft_catalog.json", "editor.gz"):
        shutil.copyfile(name, directory / name)


def package_worker(session, root, operation):
    # Mirror Android's session request/status boundary. ArtCraft uses the
    # app-UID PRoot package worker even when the GUI runs in a native chroot.
    assets = Path(__file__).parent
    assert os.getuid() != 0 and re.fullmatch("install-artcraft-[a-z]+craft", operation)
    index = root / "opt/luminux-cutefish/current/store/debian.sqlite3"
    previous = index.stat().st_ino

    def publish(seq, phase):
        stage = session / ".craft-state"
        stage.write_text(f"{seq} {operation} {phase} off\n")
        stage.replace(session / "luminux-store.status")

    publish(2, "refresh")
    with tempfile.TemporaryDirectory() as private:
        for name in ("luminux-apt.so", "cutefish-store.py", "artcraft.py"):
            shutil.copyfile(assets / name, Path(private) / name)
        args = [assets / "proot", "--kill-on-exit", "-0", "-r", root, "-w", "/", "-b", private + ":/tmp"]
        for mount in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
            args.extend(["-b", "/" + mount])
        script = (assets / "apt.sh").read_text() + '\nlive_store "$1"\n'
        args.extend(["/usr/bin/env", "-i", "HOME=/home/luminux", "SHELL=/bin/sh",
                     "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                     "LANG=C.UTF-8", "/bin/sh", "-ec", script, "store-test", operation])
        result = subprocess.run(args, timeout=1450, stdout=subprocess.PIPE, text=True,
                                env=dict(os.environ, PROOT_LOADER=str(assets / "loader")))
        print(result.stdout[-1800:], flush=True)
        result.check_returncode()
        assert "LUMINUX_STORE_ARTCRAFT_100" in result.stdout
        assert "LUMINUX_STORE_INSTALL" in result.stdout and "LUMINUX_STORE_INDEX" in result.stdout
    assert previous != index.stat().st_ino
    publish(3, "done")


def check_install(tmp, runtime, point, click, frame, type_command, stream, editor, publisher_only):
    root = Path(os.environ["TEST_ROOT"])
    publisher = root / "usr/bin" / editor
    active = root / "home/luminux/.local/share/luminux/artcraft" / editor / "active.json"
    assert not publisher.exists() and not active.exists()
    operation = "install-artcraft-" + editor
    request = tmp / ("luminux-" + operation + ".request")
    state = tmp / "artcraft.status"
    wire = tmp / "artcraft-wire"
    (tmp / "luminux-store.status").write_text("1 none idle off\n")
    # This helper never issues a package request or runs an editor. Policy
    # changes go through the same unprivileged backend as Settings.
    (tmp / "craftstore").write_text("""set -eu
key=""" + editor + """
trap 'touch /tmp/craftstore.done' EXIT
/tmp/luminux-store --search "$key" >/tmp/store.log 2>&1 &
store=$!
echo "$store" >/tmp/store.pid
while kill -0 "$store" 2>/dev/null; do
    for action in disable enable; do
        if [ -f /tmp/store-$action ]; then
            env -u LD_LIBRARY_PATH /usr/bin/python3 -I /tmp/menu_integration.py "$action" "ai.storyteller.$key.desktop"
            rm /tmp/store-$action
        fi
    done
    sleep .2
done
""")

    def await_ready(check, seconds, message):
        until = time.monotonic() + seconds
        while not check():
            if (tmp / "craftstore.done").exists() or time.monotonic() > until:
                raise AssertionError((runtime, editor, message, state.read_text() if state.exists() else ""))
            time.sleep(.2)

    def shot(name, x=78, y=295):
        time.sleep(.65)
        for i in range(4):
            point(x + i, y)
            image = frame()
        image.save(tmp / f"wayland-{editor}-{name}.png")
        return image

    def button(label):
        # Use the action chip on the first exact-name search result. Hover
        # supplies its own stable colour in both Store palettes.
        for _ in range(16):
            image = shot(label, 1055, 163)
            chip = image.crop((1024, 149, 1093, 178))
            if sum(b > r + 110 and b > g + 60 for r, g, b in chip.getdata()) > 700:
                return image
        raise AssertionError(("Missing enabled Store action", label, editor, runtime))

    def policy(action):
        mark = tmp / ("store-" + action)
        mark.touch()
        await_ready(lambda: not mark.exists(), 35, "Could not apply " + action)

    def key(sym):
        for pressed in (1, 0):
            stream.sendall(struct.pack(">BBHI", 4, pressed, 0, sym))
            time.sleep(.15)

    def mapped():
        return state.exists() and state.read_text().split()[::2][:2] == [editor, "mapped"]

    def observed():
        prefix = hashlib.sha256(editor.encode()).hexdigest()
        events = list((tmp / "w/luminux-menus").glob(prefix + "-*-*.event"))
        return max(events, key=lambda p: p.stat().st_mtime_ns).read_text() if events else ""

    def diff(before, after, rect):
        delta = ImageChops.difference(before.crop(rect), after.crop(rect)).convert("L")
        return sum(delta.histogram()[20:])

    def open_from_store(label):
        state.unlink(missing_ok=True)
        start = wire.stat().st_size
        click(1055, 163)
        await_ready(mapped, 180, "No visible editor from Open")
        time.sleep(7)
        image = shot(label)
        if editor == "photocraft" and cpu_notice(image):
            image.save(tmp / f"wayland-{editor}-{label}-notice.png")
            click(783, 426)
            time.sleep(2)
            image = shot(label)
            assert not cpu_notice(image)
        if editor == "materialcraft" and material_home(image):
            click(1129, 105)
            time.sleep(1.5)
            image = shot(label)
            assert not material_home(image)
        assert mapped(), "Editor exited following its first frame"
        return image, start

    def trace(start):
        with wire.open("rb") as f:
            f.seek(start)
            return f.read()

    type_command("sh /tmp/craftstore")
    try:
        initial = button("store-01-install")
        pid = int((tmp / "store.pid").read_text())
        click(1055, 163)
        confirm = shot("store-02-confirm")
        assert not request.exists() and diff(initial, confirm, (230, 120, 1080, 560)) > 1000
        key(ord("y"))
        await_ready(request.is_file, 10, "Store did not request installation")
        assert not request.is_symlink() and request.read_bytes() == b""
        request.unlink()
        start = time.monotonic()
        package_worker(tmp, root, operation)
        assert publisher.is_file()
        assert (root / f"usr/share/applications/ai.storyteller.{editor}.desktop").is_file()
        alias = tmp / "luminux-bin" / editor
        await_ready(alias.is_symlink, 30, "Store did not refresh the editor launcher")
        assert os.readlink(alias) == "/tmp/artcraft_launch.py"
        os.kill(pid, 0)
        button("store-03-open")
        print("Verified real App Store installation", editor, runtime, time.monotonic() - start, flush=True)
        if not publisher_only:
            await_ready(active.is_file, 160, "No approved download after installation")
            print("Verified automatic editor delivery", editor, runtime, time.monotonic() - start, flush=True)
            policy("disable")
        original, offset = open_from_store("01-original")
        assert not observed() and b".set_main_menu(" not in trace(offset)
        print("Verified publisher via App Store Open", editor, runtime, flush=True)
        if publisher_only:
            assert not active.exists()
            print("Publisher-only run. Native editor integration not exercised.", flush=True)
            return
        # Close only the exact publisher client in this disposable session.
        ids = subprocess.check_output(["pgrep", "-u", str(os.getuid()), "-f",
                                       rf"^/usr/bin/{editor}( |$)"]).split()
        assert len(ids) == 1, ids
        os.kill(int(ids[0]), signal.SIGTERM)
        await_ready(lambda: not mapped(), 20, "Publisher did not exit")
        policy("enable")
        button("store-04-reopen")
        integrated, offset = open_from_store("02-integrated")
        await_ready(lambda: observed() == "craft-exported", 15, "Missing native export")
        data = trace(offset)
        assert all(b'.set_title("' + name + b'")' in data for name in (b"File", b"Edit", b"Help"))
        assert diff(original, integrated, (44, 1, 750, 32)) > 150
        file_menu, rows = file_rows(data)
        groups = []
        for x in range(44, 755):
            if any(min(integrated.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
                if not groups or x - groups[-1][-1] > 10:
                    groups.append([])
                groups[-1].append(x)
        assert len(groups) >= 5
        x = (groups[1][0] + groups[1][-1]) // 2
        click(x, 16)
        popup = shot("03-file", x + 40, 51)
        assert re.search(rb"cutefish_menu_v1[@#]" + file_menu + rb"\.will_open\(", trace(offset))
        assert diff(integrated, popup, (x, 32, x + 220, 365)) > 1100
        expected, y, title, _, _ = next(row for row in rows if row[4] and not row[3] and
                                        row[2].startswith((b"New", b"Open", b"Add Photos")))
        print("Selecting global File command", runtime, editor, title, flush=True)
        start = wire.stat().st_size
        click(x + 40, y)
        await_ready(lambda: observed() == "craft-activated", 15, "No editor activation")
        assert re.search(rb"cutefish_menu_item_v1[@#]" + expected + rb"\.activated\(", trace(start))
        time.sleep(3)
        result = shot("04-command", 590, 420)
        assert diff(integrated, result, (240, 120, 1010, 620)) > 2000
        print("Verified real App Store Open and global File command", runtime, editor, title, flush=True)
    except Exception:
        if (tmp / "store.log").exists():
            print((tmp / "store.log").read_bytes()[-800:], flush=True)
        if state.is_file():
            print(state.read_text(), flush=True)
        shot("store-failure")
        raise
