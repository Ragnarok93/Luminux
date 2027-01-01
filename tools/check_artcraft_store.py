# SPDX-License-Identifier: GPL-3.0-or-later
"""Use Cutefish's live App Store and package worker in a clean desktop per runtime."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile
import time

from PIL import ImageChops

from check_artcraft_native import check_recent, cpu_notice, file_rows, material_home


def stage_download(directory, publisher_only):
    """Keep private candidate bytes in the job. Adapt only the feed's transport."""
    delivery = Path("app/src/main/assets/artcraft_delivery.py")
    if os.getenv("ARTCRAFT_LIVE_CATALOG") == "1":
        assert not publisher_only, "The public catalog test requires an approved editor"
        dest = directory / delivery.name
        shutil.copyfile(delivery, dest)
        dest.chmod(0o500)
        return
    if publisher_only:
        return
    source = delivery.read_text()
    # Never commit a test signing key or add a production bypass. Only the
    # isolated guest trusts this run's ephemeral public key.
    first, last = "-----BEGIN PUBLIC KEY-----", "-----END PUBLIC KEY-----"
    assert source.count(first) == source.count(last) == 1
    test_key = Path("catalog.pem").read_text().strip()
    assert test_key.startswith(first) and test_key.endswith(last)
    source = source[:source.index(first)] + test_key + source[source.index(last) + len(last):]
    remote = "https://github.com/Ragnarok93/Luminux/releases/download/"
    for original, local in ((remote + "artcraft-v1/catalog.json", "file:///tmp/artcraft_catalog.json"),
                            (remote, "file:///tmp/")):
        assert source.count('"' + original + '"') == 1
        source = source.replace('"' + original + '"', '"' + local + '"')
    (directory / "artcraft_delivery.py").write_text(source)
    for name in ("artcraft_catalog.json", "editor.gz"):
        shutil.copyfile(name, directory / name)


def verify_delivery(active, editor, publisher):
    """Bind the actual executable bytes to this candidate or main's exact approval."""
    files = Path(__file__).parent
    approvals = files / "editor-approvals.json"
    metadata = json.loads(active.read_bytes())
    assert re.fullmatch("[0-9a-f]{64}", metadata["editor"])
    build = active.parent / metadata["editor"]
    assert all((build / f).is_file() for f in (editor, "NOTICE.txt", "inventory.json"))
    if approvals.exists():
        ref = json.loads(approvals.read_bytes())[editor]
        # Verify the guest's downloaded catalog using an independent copy
        # of the production verifier, never code from the running session.
        api = runpy.run_path(str(files / "artcraft_delivery.py"))
        index = api["verify"](api["read"](active.parent.parent / "catalog.json"))
        assert index["generation"] == metadata["generation"]
        row, = [r for r in index["editors"] if r["key"] == editor and r["artifact"] == ref["sha256"]]
        assert (row["run"], row["revision"]) == (ref["run"], ref["revision"])
    else:
        row = json.loads((files / "row.json").read_bytes())
        assert row["key"] == editor
    with (build / editor).open("rb") as source, publisher.open("rb") as installed:
        assert hashlib.file_digest(source, "sha256").hexdigest() == metadata["editor"] == row["editor"]
        assert hashlib.file_digest(installed, "sha256").hexdigest() == row["publisher"]
    print("Verified", "published" if approvals.exists() else "candidate",
          "editor digest", editor, metadata["editor"], flush=True)
    return metadata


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


def check_strip(editor, original, integrated):
    # Bound the publisher's File and Edit labels on this fixed 1280x720
    # guest. Keep icons and mixed workspace tabs outside the sample. The
    # LightCraft onboarding layer darkens the labels until it is dismissed.
    x, y = {"designcraft": (70, 76), "filmcraft": (242, 78), "lightcraft": (130, 76),
            "pdfcraft": (20, 114), "photocraft": (40, 76), "texturecraft": (33, 76),
            "vectorcraft": (41, 76)}.get(editor, (6, 75))

    def glyphs(image):
        strip = image.crop((x, y, x + 210, y + 23)).convert("L")
        edges = ImageChops.difference(strip, ImageChops.offset(strip, 1, 0))
        return {i for i, value in enumerate(edges.getdata()) if value > (3 if editor == "lightcraft" else 35)}

    before, after = glyphs(original), glyphs(integrated)
    print("Publisher menu edges, retained", editor, len(before), len(before & after), flush=True)
    assert len(before) > 300, "Missing publisher File/Edit strip in baseline"
    assert len(before & after) < len(before) * .55, "Duplicate publisher menu strip"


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
while kill -0 "$store" 2>/dev/null; do
    # A native chroot can have its own PID namespace. Never interpret
    # its Store or editor PID in the host's process table.
    if [ -f /tmp/store-stop ]; then
        env -u LD_LIBRARY_PATH /usr/bin/python3 -I - "$key" <<'STOP_EDITOR'
import os, signal, sys
from pathlib import Path
sockets = [p for p in Path("/tmp/w").glob("ac-*") if p.is_socket()]
assert len(sockets) == 1, sockets
client = int(sockets[0].name[3:])
argv = Path(f"/proc/{client}/cmdline").read_bytes().split(bytes([0]))
assert argv[0].endswith(b"/usr/bin/" + sys.argv[1].encode())
os.kill(client, signal.SIGTERM)
STOP_EDITOR
        rm /tmp/store-stop
    fi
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

    def await_delivery():
        live = (Path(__file__).parent / "editor-approvals.json").exists()
        await_ready(active.is_file, 1000 if live else 180, "No approved editor after integration")
        return verify_delivery(active, editor, publisher)

    def key(*keys):
        for pressed, order in ((1, keys), (0, reversed(keys))):
            for sym in order:
                stream.sendall(struct.pack(">BBHI", 4, pressed, 0, sym))
                time.sleep(.15)

    def mapped():
        row = state.read_text().split() if state.exists() else []
        return len(row) == 5 and row[0] == editor and row[2] == "mapped"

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
        assert os.readlink(alias) in ("/tmp/artcraft_launch.py", str(tmp / "artcraft_launch.py"))
        assert not (tmp / "craftstore.done").exists(), "Store exited during package work"
        button("store-03-open")
        print("Verified real App Store installation", editor, runtime, time.monotonic() - start, flush=True)
        if not publisher_only:
            delivered = await_delivery()
            print("Verified automatic editor delivery", editor, runtime, time.monotonic() - start, flush=True)
        click(480, 163)
        time.sleep(2)  # Allow the asynchronous per-app status lookup to finish.
        details = shot("store-04-details")
        assert diff(initial, details, (400, 160, 900, 605)) > 2000
        key(0xff1b)  # Dismiss the real installed-app details dialog.
        if not publisher_only:
            policy("disable")
        original, offset = open_from_store("01-original")
        assert not observed() and b".set_main_menu(" not in trace(offset)
        print("Verified publisher via App Store Open", editor, runtime, flush=True)
        if publisher_only:
            assert not active.exists()
            print("Publisher-only run. Native editor integration not exercised.", flush=True)
            return
        # Ask Cutefish to close the unmodified publisher. If a first-run
        # dialog blocked the close, stop only the exact editor observed by
        # its launch supervisor in this disposable guest.
        key(0xffe9, 0xffc1)  # Alt+F4
        end = time.monotonic() + 6
        while mapped() and time.monotonic() < end:
            time.sleep(.2)
        if mapped():
            print("Publisher still open after Alt+F4, stopping test client", editor, flush=True)
            (tmp / "store-stop").touch()
        await_ready(lambda: not mapped(), 20, "Publisher did not exit")
        # Exercise discovery in an existing publisher installation. Clear
        # only the test user's approved build, retaining the editor and
        # preferences. Re-enable through the same backend used by the Store.
        with tempfile.TemporaryDirectory(dir=active.parent.parent) as saved:
            active.parent.rename(Path(saved) / "previous")
            assert not active.exists()
        installed = publisher.stat()
        policy("enable")
        assert await_delivery() == delivered, "Existing installation obtained a different editor"
        assert publisher.stat().st_ino == installed.st_ino and publisher.stat().st_ctime_ns == installed.st_ctime_ns
        print("Verified existing publisher migration without replacing the original", runtime, editor, flush=True)
        button("store-05-reopen")
        integrated, offset = open_from_store("02-integrated")
        await_ready(lambda: observed() == "craft-exported", 15, "Missing native export")
        data = trace(offset)
        assert all(b'.set_title("' + name + b'")' in data for name in (b"File", b"Edit", b"Help"))
        assert diff(original, integrated, (44, 1, 750, 32)) > 150
        check_strip(editor, original, integrated)
        file_menu, rows = file_rows(data)
        groups = []
        for x in range(44, 755):
            if any(min(integrated.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
                if not groups or x - groups[-1][-1] > 10:
                    groups.append([])
                groups[-1].append(x)
        assert len(groups) >= 5
        x = (groups[1][0] + groups[1][-1]) // 2

        def opens(obj):
            return len(re.findall(rb"cutefish_menu_v1[@#]" + obj + rb"\.will_open\(", trace(offset)))

        count = opens(file_menu)
        click(x, 16)
        popup = shot("03-file", x + 40, 51)
        assert opens(file_menu) > count
        assert diff(integrated, popup, (x, 32, x + 220, 365)) > 1100
        if editor == "photocraft":
            check_recent(rows, opens, point, shot, diff, x, popup)
        expected, y, title, _, _ = next(row for row in rows if row[4] and not row[3] and
                                        row[2].startswith((b"New", b"Open", b"Add Photos")))
        print("Selecting global File command", runtime, editor, title, flush=True)
        point(x + 40, y)
        time.sleep(.5)
        start = wire.stat().st_size
        click(x + 40, y)
        await_ready(lambda: observed() == "craft-activated", 15, "No editor activation")
        assert re.search(rb"cutefish_menu_item_v1[@#]" + expected + rb"\.activated\(", trace(start))
        time.sleep(3)
        result = shot("05-command", 590, 420)
        assert diff(integrated, result, (240, 120, 1010, 620)) > 2000
        print("Verified real App Store Open and global File command", runtime, editor, title, flush=True)
    except Exception:
        if (tmp / "store.log").exists():
            print((tmp / "store.log").read_bytes()[-800:], flush=True)
        for diagnostic in (state, active.parent / "progress.json"):
            if diagnostic.is_file():
                print(diagnostic.name, diagnostic.read_text()[:300], flush=True)
        if wire.exists():
            with wire.open("rb") as trace_file:
                trace_file.seek(max(0, wire.stat().st_size - 3000))
                print("Last compositor events", trace_file.read(), flush=True)
        shot("store-failure")
        raise
