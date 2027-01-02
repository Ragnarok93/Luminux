"""Exercise one catalog desktop with both real ARM64 launchers in Actions."""
import contextlib
import fcntl
import math
import wave
import os
from pathlib import Path
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid

from PIL import Image, ImageChops


PHONE = Path("/storage/emulated/0")


@contextlib.contextmanager
def phone_storage():
    # Only on a disposable Actions runner. Refuse any pre-existing /storage,
    # even an empty directory. Never clean up recursively or mount host data.
    subprocess.run(["sudo", "mkdir", "/storage"], check=True)
    note = PHONE / "Phone note.txt"
    try:
        subprocess.run(["sudo", "mkdir", PHONE.parent, PHONE], check=True)
        subprocess.run(["sudo", "chown", f"{os.getuid()}:{os.getgid()}", PHONE], check=True)
        PHONE.chmod(0o700)
        note.write_text(f"Android shared storage test {uuid.uuid4()}\n")
        identity = note.stat()
        yield
        assert os.path.samestat(note.stat(), identity)
        assert list(PHONE.iterdir()) == [note]
    finally:
        note.unlink(missing_ok=True)
        (PHONE / "Notes.txt").unlink(missing_ok=True)
        subprocess.run(["sudo", "rmdir", PHONE, PHONE.parent, "/storage"], check=True)


def await_status(base, status, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if base.with_suffix("." + status).is_file():
            return
        assert not base.with_suffix(".failed").exists(), f"{base.name} failed"
        time.sleep(.05)
    raise AssertionError(f"Missing {base.name}.{status}")


def exercise(directory, frame, expected):
    def request(name, state="done"):
        base = directory / ("test-" + name)
        base.with_suffix(".request").touch(exist_ok=False)
        await_status(base, state, 10)
        return base

    report = (directory / "graphics").read_text().splitlines()
    assert report[2] == "Xtigervnc", report
    assert report[3] == expected, report
    assert "llvmpipe" in report[1].lower() and "llvmpipe" in report[4].lower(), report
    assert report[6] == "gears"
    print("Verified guest GL and Vulkan software fallback", report[3], file=sys.stderr)
    for name in ("refresh-90-1", "refresh-120-2", "refresh-60-3", "scale-125-4", "scale-100-5"):
        request(name)
    print("Verified live refresh changes and DPI reset", file=sys.stderr)
    selection = "Luminux clipboard λ".encode()
    for action in ("copy", "paste"):
        base = directory / f"share-{action}-{uuid.uuid4().hex}"
        if action == "copy":
            base.with_suffix(".data").write_bytes(selection)
        base.with_suffix(".request").touch()
        await_status(base, "done", 9)
    assert base.with_suffix(".result").read_bytes() == selection
    print("Verified private clipboard round trip", file=sys.stderr)

    # Use the same requests as the Android session controls. Count changed
    # pixels across multiple in-demo frames, excluding the window opening.
    for name in ("vulkan-6", "opengl-7"):
        demo = request(name, "running")
        time.sleep(.7)
        changes = 0
        previous = frame()
        for _ in range(8):
            time.sleep(.35)
            current = frame()
            delta = ImageChops.difference(previous, current).convert("L")
            if sum(delta.histogram()[15:]) > 1000:
                changes += 1
            previous = current
            if changes >= 3:
                break
        assert changes >= 3 and demo.with_suffix(".running").is_file(), f"No motion during {name}"
        await_status(demo, "done", 14)
        print("Verified changing frames and completion for", name, file=sys.stderr)
    with wave.open(str(directory / "test.wav"), "wb") as wav:
        wav.setparams((2, 2, 48000, 0, "NONE", "NONE"))
        samples = (round(12000 * math.sin(2*math.pi*i/48)) for i in range(24000))
        wav.writeframes(b"".join(struct.pack("<hh", a, -a) for a in samples))
    with socket.socket(socket.AF_UNIX) as pcm:
        pcm.settimeout(10)
        pcm.connect(str(directory / "audio.pcm"))
        test = directory / "test-audio-8"
        test.with_suffix(".request").touch()
        active = 0
        pending = b""
        deadline = time.monotonic() + 12
        while active < 12000 and time.monotonic() < deadline:
            chunk = pcm.recv(8192)
            assert chunk, "Audio socket closed"
            pending += chunk
            n = len(pending) // 4 * 4
            active += sum(abs(a)>2500 and abs(a+b)<12 for a,b in struct.iter_unpack("<hh", pending[:n]))
            pending = pending[n:]
        assert active >= 12000, f"Only {active} stereo frames"
        await_status(test, "done", 8)
    print("Verified 48 kHz stereo guest output", file=sys.stderr)


def capture(directory, panel, expected):
    # Read the private socket as the app UID. Never loosen session permissions
    # so the CI user can see a native chroot's socket or authorization file.
    assert (directory / "graphics").is_file()
    assert (directory / "display-ready").read_text().strip() == "81"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(12)
        sock.connect(str(directory / "screen"))

        def read(size):
            result = bytearray()
            while len(result) < size:
                chunk = sock.recv(size - len(result))
                if not chunk:
                    raise EOFError("RFB connection stopped")
                result.extend(chunk)
            return bytes(result)

        version = read(12)
        assert version == b"RFB 003.008\n", version
        sock.sendall(version)
        assert 1 in read(read(1)[0])
        sock.sendall(b"\x01")
        assert read(4) == bytes(4)
        sock.sendall(b"\x01")
        w, h = struct.unpack(">HH", read(4))
        assert (w, h) == (1280, 720), (w, h)
        read(16)
        length = int.from_bytes(read(4), "big")
        assert length <= 4096
        read(length)
        sock.sendall(bytes([0, 0, 0, 0, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0, 0, 0, 0]))
        sock.sendall(struct.pack(">BBHi", 2, 0, 1, 0))
        # A running panel can still be waiting for its first paint. Check
        # the actual menu area as well as the entire screen on fresh installs.
        def frame():
            sock.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, w, h))
            assert read(2) == bytes(2)
            image = Image.new("RGB", (w, h))
            coverage = Image.new("1", (w, h))
            for _ in range(int.from_bytes(read(2), "big")):
                x, y, rw, rh, encoding = struct.unpack(">HHHHi", read(12))
                assert encoding == 0 and 0 < rw <= w-x and 0 < rh <= h-y
                image.paste(Image.frombytes("RGB", (rw, rh), read(rw*rh*4), "raw", "BGRX"), (x, y))
                coverage.paste(1, (x, y, x+rw, y+rh))
            assert coverage.getextrema()[0] != 0, "Incomplete RFB update"
            return image

        deadline = time.monotonic() + 35
        while True:
            image = frame()
            y = h - 24 if panel == "lxqt-panel" else (h - 48 if panel == "plasmashell" else 0)
            menu = image.crop((0, y, 160, y+24))
            visible = image.getcolors(32) is None and menu.getcolors(8) is None
            if visible or time.monotonic() >= deadline:
                image.save(sys.stdout.buffer, format="PNG")
                assert visible, "Blank desktop or missing launcher"
                break
            time.sleep(2)
        exercise(directory, frame, expected)


def check_desktop(command, panel, directory, name, expected, wayland, lease=None):
    uid = 11001 if lease else os.getuid()
    native = name.startswith("debian-cutefish-native-")
    probe = ["pgrep", "-u", str(uid), "-x", panel]
    proc = subprocess.Popen(command)
    try:
        for _ in range(150 if native else 100):
            assert proc.poll() is None, f"{name} stopped during startup"
            if subprocess.run(probe, stdout=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError(f"{name} did not start {panel}")
        time.sleep(5)
        # Supply the reader on stdin. The isolated UID need not access the
        # repository, and only the parent writes the evidence to the job.
        reader = ["/usr/bin/python3", "-u", "-"]
        reader.extend([directory, "--debian"] if wayland else ["--capture", directory, panel, expected])
        cutefish = name.startswith("debian-cutefish-")
        if native:
            reader.append("--cutefish-native")
            if name.startswith("debian-cutefish-native-chromium-"):
                reader.append("--chromium")
            if name.startswith("debian-cutefish-native-audacity-"):
                reader.append("--audacity")
            if name.startswith("debian-cutefish-native-reaper-"):
                reader.append("--reaper")
            if name.startswith("debian-cutefish-native-menus-"):
                reader.append("--menus")
            if name.startswith("debian-cutefish-native-artcraft-"):
                reader.extend(["--artcraft", os.environ["EDITOR_NAME"]])
                if name.startswith("debian-cutefish-native-artcraft-store-"):
                    reader.append("--artcraft-store")
                    if os.environ.get("ARTCRAFT_PUBLISHER_ONLY") == "1":
                        reader.append("--publisher-only")
            if name.startswith("debian-cutefish-native-windows-"):
                reader.append("--windows")
        elif cutefish:
            reader.append("--cutefish")
        if lease:
            reader = ["sudo", "setpriv", "--clear-groups", "--reuid=11001", "--regid=11001", *reader]
        assert proc.poll() is None
        subprocess.run(probe, check=True)
        if native:
            assert subprocess.run(["pgrep", "-u", str(uid), "-x", "lxqt-panel"]).returncode == 1
        elif cutefish:
            # pgrep -x only matches the first 15 characters of process names.
            for app in ("cutefish-filemanager", "cutefish-terminal"):
                subprocess.run(["pgrep", "-u", str(uid), "-f", rf"(^|/){app}( |$)"], check=True)
        else:
            terminal = {"lxqt-panel": "qterminal", "xfce4-panel": "xfce4-terminal", "plasmashell": "konsole"}[panel]
            subprocess.run(["pgrep", "-u", str(uid), "-x", terminal], check=True)
        subprocess.run(["pgrep", "-u", str(uid), "-x", "labwc" if wayland else "openbox"], check=True)
        if wayland:
            # The bridge closes after its only viewer disconnects.
            with open("tools/check-wayland.py", "rb") as source, tempfile.TemporaryDirectory() as files:
                live = native and "--chromium" not in reader
                if live:
                    # Run package work as the app UID, outside the desktop's
                    # chroot. Only expose the exact test helper and inputs.
                    # sudo helper desktop[-browser] ROOT UUID [options...]
                    root = command[3] if lease else command[command.index("-r") + 1]
                    for path in ("tools/check_live_store.py", "tools/apt.sh", "luminux-apt.so",
                                 "proot/src/proot", "proot/src/loader/loader",
                                 "app/src/main/assets/cutefish-store.py"):
                        shutil.copy(path, files)
                    if "--artcraft" in reader:
                        shutil.copy("tools/check_artcraft_native.py", files)
                    if "--artcraft-store" in reader:
                        shutil.copy("tools/check_artcraft_store.py", files)
                        shutil.copy("app/src/main/assets/artcraft.py", files)
                        # Keep independent approval inputs and verification
                        # code with the host reader, outside the guest.
                        if os.getenv("ARTCRAFT_LIVE_CATALOG") == "1":
                            shutil.copy("ci/editor-approvals.json", files)
                            shutil.copy("app/src/main/assets/artcraft_delivery.py", files)
                        elif "--publisher-only" not in reader:
                            shutil.copy("row.json", files)
                    if "--audacity" in reader:
                        shutil.copy("tools/check_audacity.py", files)
                    if "--reaper" in reader:
                        shutil.copy("tools/check_reaper.py", files)
                    if "--menus" in reader:
                        for test in ("check_menu_geany.py", "check_menu_apps.py", "check_menu_terminal.py",
                                     "check_menu_qt.py", "check_menu_snapping.py", "check_menu_controls.py"):
                            shutil.copy(Path("tools") / test, files)
                    shutil.copy("tools/check-defaults-live.py", Path(files) / "check_defaults_live.py")
                    Path(files).chmod(0o755)
                    pos = reader.index("/usr/bin/python3")
                    reader[pos:pos] = ["/usr/bin/env", f"PYTHONPATH={files}", f"TEST_ROOT={root}"]
                timeout = 2100 if "--artcraft-store" in reader else 950 if live else 300 if native else 240
                if "--artcraft-store" in reader and os.getenv("ARTCRAFT_LIVE_CATALOG") == "1":
                    timeout = 4200
                subprocess.run(reader, stdin=source, check=True, timeout=timeout)
        else:
            with open(__file__, "rb") as source, open(f"desktop-{name}.png", "wb") as dest:
                subprocess.run(reader, stdin=source, stdout=dest, check=True, timeout=160)
            assert proc.poll() is None
            subprocess.run(probe, check=True)
        print(f"Verified {name} panel, terminal and desktop output", flush=True)
    finally:
        if lease:
            lease.close()
        else:
            proc.send_signal(signal.SIGQUIT)
        status = proc.wait(timeout=20)
        if wayland and not lease:
            save_frames(directory, name)
    if lease and not wayland:
        assert status == 0, status
    assert subprocess.run(probe).returncode == 1, f"{panel} survived session stop"
    if native:
        assert subprocess.run(["pgrep", "-u", str(uid), "-f", r"(^|/)cutefish-(terminal|calculator)( |$)"]).returncode == 1
    assert subprocess.run(["pgrep", "-u", str(uid), "-x", "Xvnc|Xtigervnc|labwc|luminux-wl"]).returncode == 1


def save_frames(session, name):
    for image in session.glob("wayland*.png"):
        if not image.is_symlink() and image.is_file():
            shutil.copyfile(image, f"{name}-{image.name}")


def check_brave_row(proot, shell, installed):
    # Use a fresh desktop account process at each end of the real install.
    script = r"""
export QT_QPA_PLATFORM=offscreen LUMINUX_CATALOG_INSTALL=1
export XDG_DATA_DIRS=/opt/luminux-cutefish/current/usr/share:/usr/local/share:/usr/share
python3 /tmp/luminux-store --sync-icons
python3 - "$1" <<'PY'
import hashlib
from pathlib import Path
import runpy, sys
from unittest.mock import patch
from PyQt6.QtGui import QIcon, QImage
from PyQt6.QtWidgets import QApplication, QPushButton, QLabel
store = runpy.run_path("/tmp/luminux-store")
apps = store["catalog"]()
brave = apps["brave-browser"]
assert brave.installed == (sys.argv[1] == "after")
assert brave.icon_path == "/tmp/brave.svg"
def review(qt):
    window = next(w for w in qt.topLevelWidgets() if w.objectName() == "store")
    next(w for w in window.group.buttons() if w.accessibleName() == "Internet").click()
    qt.processEvents()
    bar = window.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    qt.processEvents()
    buttons = {b.accessibleName(): b for b in window.scroll.findChildren(QPushButton)}
    assert ("Open Brave" if brave.installed else "Install Brave") in buttons, list(buttons)
    labels = buttons["Details for Brave"].findChildren(QLabel)
    art = QIcon(brave.icon_path)
    expected = store["render_app_icon"](art, brave.name, brave.id, 44).toImage()
    assert any(w.pixmap() and w.pixmap().toImage() == expected for w in labels)
    # Use the actual Debian desktop ID and the same artwork as the Store.
    # A catalog offer alone must not create a shell icon for an absent app.
    files = list(Path("/tmp/luminux-icons").glob("*-brave-browser.png"))
    if brave.installed:
        desktop = Path(store["launcher_for"](brave.id))
        tile, = files
        digest = hashlib.sha256(tile.read_bytes()).hexdigest()
        assert tile.name == f"{digest}-{desktop.stem}.png"
        image = QImage(str(tile))
        assert image.width() == image.height() == 128
        fmt = QImage.Format.Format_RGBA8888
        assert image.convertToFormat(fmt) == store["app_icon"](brave, 128).toImage().convertToFormat(fmt)
    else:
        assert not files, files
    for size in (44, 64):
        image = store["app_icon"](brave, size).toImage()
        assert image.pixelColor(0, 0).alpha() < 32
        assert sum(c.red() > 210 and c.blue() < 100 for x in range(size) for y in range(size)
                   for c in [image.pixelColor(x, y)]) > size ** 2 * .05
    assert window.grab().save("/tmp/internet.png")
    window.close()
    return 0
with patch.object(QApplication, "exec", review):
    assert store["window"](apps) == 0
PY
"""
    phase = "after" if installed else "before"
    with tempfile.TemporaryDirectory() as stage:
        shutil.copyfile("app/src/main/assets/cutefish-store.py", Path(stage) / "luminux-store")
        shutil.copyfile("app/src/main/assets/brave.svg", Path(stage) / "brave.svg")
        subprocess.run([*proot, "-i", "1000:1000", "-b", stage + ":/tmp", *shell,
                        "-ec", script, "brave-row", phase], check=True, timeout=60)
        shutil.copyfile(Path(stage) / "internet.png", f"store-brave-{phase}.png")
    print("Verified Brave artwork and action", phase, "installation", flush=True)


def check_repository(proot, shell):
    import hashlib
    import re

    # Use the same installer as an approved Android request, never an
    # in-session root service. The package is outside the featured set.
    install = Path("tools/apt.sh").read_text() + '\ninstall_store_package "$1"\n'
    store = "/opt/luminux-cutefish/current/usr/bin/luminux-store"
    with tempfile.TemporaryDirectory() as stage:
        shutil.copyfile("luminux-apt.so", Path(stage) / "luminux-apt.so")

        def guest(uid, script, *args, code=0):
            result = subprocess.run([*proot, "-i", uid, "-b", stage + ":/tmp", *shell,
                                     "-ec", script, "store-test", *args], timeout=300)
            assert result.returncode == code, result.returncode

        def check(script):
            guest("1000:1000", f"""python3 - <<'PY'
import os, runpy
from pathlib import Path
api = runpy.run_path('{store}')
{script}
PY""")

        check(r"""
import sqlite3
from io import StringIO

# A secondary action cannot make an unlaunchable package appear usable,
# or suppress the main GUI launcher by specifying a terminal.
entry = Path("/tmp/example.desktop")
def launcher(body):
    entry.write_text("[Desktop Entry]\nName=Example\n" + body)
    return api["desktop_launcher"](entry)
assert launcher("Type=Application\nExec=/bin/true %F\n[Desktop Action Shell]\nTerminal=true\n")
assert launcher("Type=Application\nDBusActivatable=true\n")
assert not launcher("Type=Link\nExec=/bin/true\n")
assert not launcher("Type=Application\n[Desktop Action Test]\nExec=/bin/true\n")
for invalid in ("NoDisplay=true", "Terminal=true", "Hidden=true", "TryExec=/nonexistent/example"):
    assert not launcher("Type=Application\nExec=/bin/true\n" + invalid)
entry.unlink()
assert not api["desktop_launcher"](entry)

# A foreign variant must never shadow the native version of the same app.
records = "".join(f"Package: sample\nVersion: 1\nArchitecture: {arch}\n"
                  f"Filename: pool/sample_1_{arch}.deb\nSize: 64\nSHA256: {'a' * 64}\n\n"
                  for arch in ("amd64", "arm64", "i386", "all", "armhf"))
rows = list(api["package_rows"](StringIO(records)))
assert len(rows) == 1 and rows[0][-1] == "arm64", rows
with sqlite3.connect(api["INDEX"].as_uri() + "?mode=ro", uri=True) as db:
    assert db.execute("SELECT DISTINCT architecture FROM packages").fetchall() == [("arm64",)]
assert all(a.id != "debian-archive-keyring" for a in api["repository"]("debian-archive-keyring"))
apps = api["repository"]()
assert len(apps) >= 90
assert all(a.architecture == "arm64" for a in apps)
assert {a.category for a in apps} == set(api["FEATURED"])
assert {"chromium", "firefox-esr", "krita", "vlc", "libreoffice-writer"} <= {a.id for a in apps}
from unittest.mock import patch
writer = next(item for item in apps if item.id == "libreoffice-writer")
from dataclasses import replace
candidates = [replace(writer, architecture="amd64"), replace(writer, id="libreoffice-dev"),
              replace(writer, repo=False), replace(writer, id="not-libreoffice"), writer]
assert api["reef_office_choices"](candidates) == [writer]
assert all(app.repo and app.architecture == "arm64" and app.id.startswith("libreoffice-")
           for app in api["reef_office_choices"](apps))
with patch.dict(os.environ, {"WAYLAND_DISPLAY":"cutefish-0", "DISPLAY":""}):
    with patch.dict(api["needs_office_backend"].__globals__, installed_packages=lambda: {"libreoffice-writer"}):
        assert api["needs_office_backend"](writer)
        os.environ["DISPLAY"] = ":1"
        assert not api["needs_office_backend"](writer)
        del os.environ["DISPLAY"]
    for plugin in ("libreoffice-gtk3", "libreoffice-qt6"):
        with patch.dict(api["needs_office_backend"].__globals__, installed_packages=lambda: {"libreoffice-writer",plugin}):
            assert not api["needs_office_backend"](writer)
print("Verified", len(apps), "featured ARM64 Debian apps across all eight categories", flush=True)
app = api["repository"]("galculator")[0]
assert app.id == "galculator" and app.version and app.size > 0 and app.id not in api["PICKS"]
assert not app.installed
marker = Path("/tmp/luminux-install-galculator.request")
try:
    api["perform"](app, "install")
except api["StoreError"]:
    pass
else:
    raise AssertionError("Requested install without catalog access")
assert not marker.exists()
os.environ["LUMINUX_CATALOG_INSTALL"] = "1"
brave = api["catalog"]()["brave-browser"]
assert brave.architecture == "arm64" and brave.category == "Internet"
assert Path(brave.icon_path).name == "brave.svg" and Path(brave.icon_path).is_file()
if not brave.installed:
    api["perform"](brave, "install")
    assert Path("/tmp/luminux-install-brave-browser.request").read_bytes() == b""
reef = api["catalog"]()["cutefish-reef"]
assert reef.architecture == "arm64" and reef.repo
if reef.installed:
    assert api["read_file"](api["REEF_INFO"], 4096, allow_empty=True) == b""
else:
    api["perform"](reef, "install")
    assert Path("/tmp/luminux-install-cutefish-reef.request").read_bytes() == b""
api["perform"](app, "install")
assert marker.read_bytes() == b""
for op in ("check", "update", "auto-on", "auto-off"):
    api["send_request"](op)
    assert Path("/tmp/luminux-store-" + op + ".request").read_bytes() == b""
for op in ("install-galculator:amd64", "update --force-yes", "auto-on/", "install-../x", "windows-update", "runtimes-update", "reef-update"):
    try:
        api["send_request"](op)
    except api["StoreError"]:
        pass
    else:
        raise AssertionError(op)
state = Path("/tmp/luminux-store.status")
state.write_text("18 update upgrade on\n")
assert api["package_status"]() == api["PackageStatus"](18, "update", "upgrade", True)
state.write_text("19 bad invalid off\n")
assert api["package_status"]() is None
for phase, message in {**api["BRAVE_PROGRESS"], **api["BRAVE_ERRORS"]}.items():
    state.write_text(f"20 install-brave-browser {phase} off\n")
    status = api["package_status"]()
    assert status and api["operation_message"](status) == message
    state.write_text(f"21 install-galculator {phase} off\n")
    assert api["package_status"]() is None
state.unlink()
state.symlink_to(marker)
assert api["package_status"]() is None
""")
        for rejected in ("chromium:amd64", "debian-archive-keyring", "luminux-no-such-package-001"):
            guest("0:0", install, rejected, code=100)
        # Stop at the install boundary and check a real signed catalog plan.
        # No need to install a second office suite on every CI runner.
        guest("0:0", Path("tools/apt.sh").read_text() + r"""
install_apt() {
    test "$#" = 3
    test "$1" = --no-install-recommends
    case "$2" in libreoffice-writer:arm64=?*) ;; *) exit 1 ;; esac
    test "$3" = libreoffice-gtk3:arm64
    apt-get --simulate --no-remove install "$@" > /tmp/office-plan
    grep -q '^Inst libreoffice-gtk3 ' /tmp/office-plan || dpkg-query -W -f='${db:Status-Status}' libreoffice-gtk3:arm64 | grep -qx installed
    echo "Verified LibreOffice Writer includes the Debian ARM64 Wayland plugin"
    exit 0
}
install_store_package libreoffice-writer
""")
        # Simulate an empty Android cache. Verify the actual downloaded
        # archive against the same SHA-256 acquisition plan Android reads.
        folder = Path(stage)
        (folder / "luminux-cache-1.ready").touch()
        guest("0:0", "LUMINUX_APT_CACHE=1\n" + install, "galculator")
        plan = (folder / "luminux-cache-1.plan").read_text()
        match = re.search(r"^'https?://[^'\s]+' (galculator_[\w.%+~-]+_arm64\.deb) (\d+) SHA256:([a-fA-F0-9]{64})$",
                          plan, re.M)
        assert match, plan
        name, size, digest = match.groups()
        payload = (folder / name).read_bytes()
        assert len(payload) == int(size) and hashlib.sha256(payload).hexdigest() == digest
        print("Verified ARM64-only package selection and signed APT cache plan", flush=True)
        guest("0:0", store + " --refresh-index")
        check("""
app = api["repository"]("galculator")[0]
assert app.installed and app.can_open and app in api["installed_desktop_apps"]()
executable, args = api["launch_args"](app)
assert executable == "/usr/bin/gio" and Path(executable).exists()
assert args == ["launch", "/usr/share/applications/galculator.desktop"], args
print("Verified repository search, request, unavailable package rejection, install, refresh and launcher", flush=True)
""")
        # Pin every other package in the disposable rootfs out of this test.
        # Exercise real apt/dpkg with an older, empty fixture and the signed
        # ARM64 candidate, even on days with no outstanding Debian updates.
        shutil.copyfile("app/src/main/assets/cutefish-store.py", folder / "cutefish-store.py")
        live = Path("tools/apt.sh").read_text() + '\nlive_store "$1"\n'
        guest("0:0", live, "update --force-yes", code=64)
        guest("0:0", live, "install-galculator:amd64", code=100)
        root = Path(proot[proot.index("-r") + 1])
        with (root / "var/lib/dpkg/lock-frontend").open("r+b") as lock:
            fcntl.lockf(lock, fcntl.LOCK_EX)
            guest("0:0", live, "check", code=103)
        guest("0:0", """mkdir -p /tmp/older/DEBIAN
cat >/tmp/older/DEBIAN/control <<'END'
Package: galculator
Version: 0~luminux
Architecture: arm64
Maintainer: CI <ci@example.invalid>
Description: Empty update fixture
END
cat >/etc/apt/preferences.d/luminux-ci <<'END'
Package: galculator
Pin: version *
Pin-Priority: 900

Package: *
Pin: release *
Pin-Priority: -1
END
dpkg-deb --build --root-owner-group /tmp/older /tmp/older.deb
dpkg --remove galculator
dpkg -i /tmp/older.deb
apt-mark hold galculator""")
        guest("0:0", live, "update")
        guest("0:0", """test "$(dpkg-query -W -f='${Version}' galculator)" = '0~luminux'
apt-mark unhold galculator""")
        check("""
items, common = api["update_plan"]()
assert len(items) == 1 and items[0][:2] == ("galculator", "0~luminux") and not common, (items, common)
""")
        guest("0:0", live, "update")
        check("""
import subprocess
app = api["repository"]("galculator")[0]
version = subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", "galculator"], text=True)
assert app.version == version != "0~luminux" and app.installed and app.can_open
assert api["update_plan"]() == ([], 0)
print("Verified package lock refusal, held item, signed upgrade and empty update plan", flush=True)
""")
        # Simulate an older installed Reef in this disposable guest only.
        # The automatic job must replace it from the dedicated signed source.
        guest("0:0", """rm /etc/apt/preferences.d/luminux-ci
mkdir -p /tmp/reef-old/DEBIAN /tmp/reef-old/usr/bin
cat >/tmp/reef-old/DEBIAN/control <<'END'
Package: cutefish-reef
Version: 0~luminux
Architecture: arm64
Maintainer: CI <ci@example.invalid>
Description: Empty Reef upgrade fixture
END
touch /tmp/reef-old/usr/bin/reef
chmod 755 /tmp/reef-old/usr/bin/reef
dpkg-deb --build --root-owner-group /tmp/reef-old /tmp/reef-old.deb
dpkg -i /tmp/reef-old.deb
test ! -s /usr/bin/reef""")
        guest("0:0", live, "check")
        check("""
items, unused = api["update_plan"]()
assert any(row[:2] == ("cutefish-reef", "0~luminux") for row in items), items
""")
        guest("0:0", live, "reef-update")
        guest("0:0", """test -s /usr/bin/reef
test ! -s /var/lib/luminux-reef/versions
dpkg --compare-versions "$(dpkg-query -W -f='${Version}' cutefish-reef)" gt '0~luminux'
echo "Verified signed automatic Reef upgrade from an older ARM64 package." """)
        # Simulate a managed pre-Mono installation in this disposable fixture.
        guest("0:0", """test -f /var/lib/luminux-windows/managed
mv /usr/share/wine/mono/wine-mono-11.3.0 /tmp/old-mono
rm /var/lib/luminux-windows/desktop-v1""")
        guest("0:0", live, "check")
        check("""
items, unused = api["update_plan"]()
assert ("wine-mono", "", "11.3.0") in items, items
""")
        guest("0:0", live, "windows-update")
        guest("0:0", """test -s /usr/share/wine/mono/wine-mono-11.3.0/support/winemono-support.msi
test -f /var/lib/luminux-windows/desktop-v1
test ! -s /var/lib/luminux-windows/versions
echo "Verified independent Windows Apps upgrade from an EXE-only installation." """)


def stage_windows_apps(directory):
    """Standalone PE fixtures, compiled on Actions with no Windows SDK."""
    with tempfile.TemporaryDirectory() as tmp:
        for target in ("aarch64", "x86_64", "i686"):
            subprocess.run(["clang", "-target", target+"-pc-windows-msvc", "-ffreestanding",
                            "-x", "c", "-O2", "-c", "-", "-o", "app.obj"], cwd=tmp, check=True,
                           text=True, input="int entry(void){return 37;}")
            subprocess.run(["lld-link", "/entry:entry", "/nodefaultlib", "/subsystem:console",
                            "/out:"+str(directory/(target+".exe")), "app.obj"], cwd=tmp, check=True)
        definition = Path(tmp) / "user.def"
        definition.write_text("LIBRARY USER32.dll\nEXPORTS\nCreateWindowExA\nShowWindow\nUpdateWindow\nDestroyWindow\nTranslateMessage\nDispatchMessageA\nSetTimer\nGetMessageA\n")
        subprocess.run(["llvm-dlltool", "-m", "i386:x86-64", "-d", "user.def", "-l", "user.lib"],
                       cwd=tmp, check=True)
        # A freestanding entry point has no CRT exit handler. Returning
        # only ends the main thread and leaves Wine's Wayland thread running.
        (Path(tmp)/"kernel.def").write_text("LIBRARY KERNEL32.dll\nEXPORTS\nExitProcess\n"
                                          "CreateFileW\nReadFile\nWriteFile\nFlushFileBuffers\nCloseHandle\n")
        subprocess.run(["llvm-dlltool", "-m", "i386:x86-64", "-d", "kernel.def", "-l", "kernel.lib"],
                       cwd=tmp, check=True)
        window = """
typedef void *H;
__declspec(dllimport) void ExitProcess(unsigned);
__declspec(dllimport) H CreateWindowExA(unsigned,const char*,const char*,unsigned,int,int,int,int,H,H,H,H);
__declspec(dllimport) int ShowWindow(H,int),UpdateWindow(H),DestroyWindow(H);
__declspec(dllimport) int TranslateMessage(H);
__declspec(dllimport) long long DispatchMessageA(H);
__declspec(dllimport) unsigned long long SetTimer(H,unsigned long long,unsigned,H);
__declspec(dllimport) int GetMessageA(H,H,unsigned,unsigned);
int entry(void) {
    H w=CreateWindowExA(0,"STATIC","Hello from Luminux",0x00cf0000,80,100,440,260,0,0,0,0);
    if(!w) return 49;
    ShowWindow(w,1);
    UpdateWindow(w);
    struct { H hwnd; unsigned id; unsigned pad[16]; } msg;
    if(!SetTimer(w,1,1800,0)) return 48;
    while (GetMessageA(&msg,0,0,0)>0 && msg.id!=0x113) {
        TranslateMessage(&msg);
        DispatchMessageA(&msg);
    }
    DestroyWindow(w);
    ExitProcess(37);
    return 37;
}"""
        subprocess.run(["clang","-target","x86_64-pc-windows-msvc","-ffreestanding","-x","c",
                        "-O2","-c","-","-o","gui.obj"], cwd=tmp, input=window, text=True, check=True)
        subprocess.run(["lld-link","/entry:entry","/nodefaultlib","/subsystem:windows",
                        "/out:"+str(directory/"window.exe"),"gui.obj","user.lib","kernel.lib"], cwd=tmp, check=True)
        # Keep the Windows installer fixture in CI. No third-party app,
        # Windows SDK or redistributable is shipped in the Android package.
        subprocess.run(["clang", "-target", "x86_64-pc-windows-msvc", "-ffreestanding",
                        "-O2", "-c", str(Path("tools/windows-document.c").resolve()), "-o", "editor.obj"],
                       cwd=tmp, check=True)
        subprocess.run(["lld-link", "/entry:entry", "/nodefaultlib", "/subsystem:console",
                        "/out:editor.exe", "editor.obj", "kernel.lib"], cwd=tmp, check=True)
        shutil.copyfile("tools/windows-document.wxs", Path(tmp)/"editor.wxs")
        subprocess.run(["wixl", "-a", "x64", "-o", str((directory/"Luminux Editor Setup.msi").resolve()),
                        "editor.wxs"], cwd=tmp, check=True)
        # A second application opens the native editor's output through the
        # .NET Framework file API and writes a managed document to drive C.
        (Path(tmp)/"Review.cs").write_text(r"""
using System.IO;
class Review {
    static int Main() {
        string text = File.ReadAllText(@"C:\Reviewed notes.txt");
        if (!text.StartsWith("REVIEW ")) return 51;
        File.WriteAllText(@"C:\Managed notes.txt", "Approved " + text);
        return 0;
    }
}
""")
        subprocess.run(["mcs", "-platform:x86", "-target:exe",
                        "-out:"+str((directory/"Review Notes.exe").resolve()), "Review.cs"],
                       cwd=tmp, check=True)
    shutil.copyfile(Path(os.environ["RUNNER_TEMP"]) / "7zr.exe", directory / "7zr.exe")
    shutil.copyfile(Path(os.environ["RUNNER_TEMP"]) / "notepad.zip", directory / "notepad.zip")
    (directory / "check-windows-guest.py").write_text("""
from pathlib import Path
import runpy, subprocess, os
assert os.getuid() != 0
store = runpy.run_path("/tmp/luminux-store")
app = store["catalog"]()["hangover-wine"]
assert app.installed and store["launch_args"](app) == ("/tmp/luminux-windows", [])
assert (Path.home()/".local/share/applications/luminux-windows.desktop").is_file()
subprocess.run(["/tmp/luminux-windows","--self-test"],check=True,timeout=20)
api = runpy.run_path("/tmp/luminux-windows")
route,env = api["graphics"](True)
assert route == "software"
for filename,arch in [("aarch64", "arm64"), ("i686","x86"), ("x86_64","x64"), ("window","x64")]:
    path = Path("/tmp")/(filename+".exe")
    assert api["pe_arch"](path) == arch
    print("Starting",path.name,arch)
    if filename == "window": Path("/tmp/windows-gui").touch()
    code = api["run_exe"](path,env)
    print("Windows",path.name,arch,"returned",code)
    assert code == 37
prefix = Path(env["WINEPREFIX"])
assert (prefix / "drive_c/windows").is_dir()
assert (prefix / ".luminux-driver").read_text() == "wayland,x11"
installer = Path("/tmp/Luminux Editor Setup.msi")
name = "Luminux Editor.exe"
def editors():
    return [p for p in api["installed_programs"]() if p.name == name]
assert not editors(), "The MSI fixture remained installed from a previous run"
print("Installing x64 document editor via Windows Installer")
code = api["run_msi"](installer, env, quiet=True, approved=installer.stat())
assert code == 0, ("MSI install", code)
matches = editors()
assert len(matches) == 1, ("Windows app discovery", matches)
editor = matches[0]
assert editor.parent.name == "Luminux Test" and api["pe_arch"](editor) == "x64"
drive = prefix / "drive_c"
notes = drive / "Project notes.txt"
reviewed = drive / "Reviewed notes.txt"
# Use unique text on each launch, so a previous result cannot pass this check.
payload = b"Review " + os.urandom(16).hex().encode("ascii") + b"\\r\\n"
notes.write_bytes(payload)
code = api["run_exe"](editor, env, approved=editor.stat())
assert code == 0, ("Document edit", code)
assert reviewed.read_bytes() == payload.upper()
code = api["run_msi"](installer, env, quiet=True, uninstall=True, approved=installer.stat())
assert code == 0, ("MSI uninstall", code)
assert not editor.exists() and not editors()
assert notes.read_bytes() == payload and reviewed.read_bytes() == payload.upper()
print("Verified MSI install, x64 app discovery, Win32 document editing, uninstall and preserved files")
managed = Path("/tmp/Review Notes.exe")
assert api["pe_arch"](managed) == "x86"
print("Starting x86 .NET Framework document reviewer")
code = api["run_exe"](managed, env, approved=managed.stat())
assert code == 0, ("Wine Mono", code)
assert (drive / "Managed notes.txt").read_bytes() == b"Approved " + payload.upper()
print("Verified x86 managed application and .NET Framework file I/O via Wine Mono")
import tempfile
seven = Path("/tmp/7zr.exe")
assert api["pe_arch"](seven) == "x86"
with tempfile.TemporaryDirectory(dir=drive) as folder:
    work = Path(folder)
    document = work / "Reviewed notes.txt"
    document.write_bytes(reviewed.read_bytes())
    assert api["execute"]([str(seven), "a", "-mx1", "-mmt1", "notes.7z", document.name], work, env, None) == 0
    document.unlink()
    assert api["execute"]([str(seven), "x", "notes.7z"], work, env, None) == 0
    assert document.read_bytes() == payload.upper()
print("Verified document archive and extraction with upstream x86 7-Zip")
import zipfile
with tempfile.TemporaryDirectory(dir=drive) as npp:
    with zipfile.ZipFile("/tmp/notepad.zip") as z:
        z.extractall(npp)
    exe = Path(npp)/"notepad++.exe"
    assert api["pe_arch"](exe) == "x64"
    note = drive / "Luminux project.txt"
    note.write_text("Windows Apps document test")
    def ready():
        print("Started Notepad++ x64 on Wayland")
        Path("/tmp/test-npp").touch()
    code = api["run_exe"](exe, env, started=ready, approved=exe.stat(), document=(note, note.stat()))
    assert code == 0, ("Notepad++ exit", code)
    assert note.read_text() == "hello luminux\\nWindows Apps document test"
    print("Verified Notepad++ x64, document open, keyboard input, save and close")
subprocess.run(["/usr/bin/wineserver","-w"], env=env,timeout=45, check=True)
assert (prefix / "user.reg").is_file()
""")


def stage_arm64_app(directory):
    # Self-contained Mach-O executable. No Apple SDK or third-party software.
    # The temporary link stub only supplies an install name. Reef supplies libSystem.
    bundle = directory / "ReefFixture.app/Contents"
    (bundle / "MacOS").mkdir(parents=True)
    import plistlib
    (bundle / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleExecutable": "ReefFixture", "CFBundleName": "ReefFixture",
        "CFBundleIdentifier": "app.luminux.fixture", "CFBundlePackageType": "APPL",
    }))
    binary = bundle / "MacOS/ReefFixture"
    linker = shutil.which("ld64.lld") or str(next(Path("/usr/lib").glob("llvm-*/bin/ld64.lld")))
    link = [linker, "-arch", "arm64", "-platform_version", "macos", "13.0", "13.0", "-fixup_chains"]
    with tempfile.TemporaryDirectory() as scratch:
        for name, source in [("app", "extern void _exit(int); int main(void){_exit(37); return 1;}"),
                             ("stub", "void _exit(int status){}")]:
            subprocess.run(["clang", "-x", "c", "-target", "arm64-apple-macos11", "-c", "-ffreestanding",
                            "-O2", "-o", name+".o", "-"], input=source, text=True, check=True, cwd=scratch)
        subprocess.run([*link, "-dylib", "-install_name", "/usr/lib/libSystem.B.dylib", "-o", "system.dylib",
                        "stub.o"], cwd=scratch, check=True)
        subprocess.run([*link, "-e", "_main", "-o", binary, "app.o", "system.dylib"], cwd=scratch, check=True)


def prepare_native_apt(base, root, helper, accounts, store):
    token = str(uuid.uuid4())
    stage = base / "cache" / f"apt-{token}"
    stage.mkdir(mode=0o700, parents=True)
    (stage / "passwd").write_bytes(accounts)
    script = r"""
set -eu
test "$(id -u)" = 11001
test "$HOME" = /tmp
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
grep -Eq '^[^ ]+ /proc proc ro[, ]' /proc/mounts
test ! -e /dev/kvm && test ! -e /dev/dri && test ! -d /home/luminux
test ! -e "/mnt/Android/Phone note.txt"
test -z "${LUMINUX_KVM_FD:-}" && test -z "${PROOT_LOADER:-}"
"""
    if store:
        shutil.copyfile("app/src/main/assets/cutefish-store.py", stage / "cutefish-store.py")
        (stage / "luminux-cache-1.ready").touch()
        (stage / "apt-operation").write_text("install-hello")
        script += 'luminux_phase=prepare\nLUMINUX_APT_CACHE=1\nset -- "$(cat /tmp/apt-operation)"\n'
    script += Path("tools/apt.sh").read_text() + ('\nlive_store "$1"\n' if store else "\nrefresh_apt\n")
    (stage / "apt-prepare.sh").write_text(script)
    with (stage / "lease").open("wb") as lease:
        subprocess.run(["sudo", "chown", "-hR", "11001:11001", base], check=True)
        command = ["sudo", helper, "apt", root, token]
        assert subprocess.run(command, timeout=15).returncode == 125
        fcntl.lockf(lease, fcntl.LOCK_EX, 1)
        assert subprocess.run([*command, "128"], timeout=15).returncode == 125
        subprocess.run(command, check=True, timeout=240)
    assert not os.path.ismount(root / "home")
    assert not os.path.ismount(root / "tmp")
    return stage


def check_native_apply(proot, shell, root, stage):
    assert not (root / "usr/bin/hello").exists()
    assert (stage / "luminux-prepared").read_text().startswith("hello:arm64=")
    command = proot.copy()
    command[command.index("-r") + 1] = root
    script = "luminux_phase=apply\n" + Path("tools/apt.sh").read_text() + r"""
refresh_apt() { exit 74; }
live_store "$1"
"""
    def apply(directory, status):
        result = subprocess.run([*command, "-0", "-b", str(directory) + ":/tmp", *shell, "-ec",
                                 script, "luminux-store", "install-hello"], timeout=180)
        assert result.returncode == status, result.returncode

    with tempfile.TemporaryDirectory() as scratch:
        altered = Path(scratch) / "altered"
        shutil.copytree(stage, altered, symlinks=True)
        archive, = altered.glob("hello_*_arm64.deb")
        payload = archive.read_bytes()
        archive.write_bytes(bytes([payload[0] ^ 1]) + payload[1:])
        apply(altered, 100)
    assert not (root / "usr/bin/hello").exists()
    apply(stage, 0)
    assert (root / "usr/bin/hello").is_file()
    print("Verified native app-UID download, tamper refusal and offline simulated-root install")


def check_profile(profile, environment):
    assert profile in ("debian", "ubuntu")
    darling = environment == "cutefish-darling"
    if darling:
        environment = "cutefish"
    shared = environment == "cutefish-chromium-shared"
    browser = environment == "cutefish-chromium" or shared
    windows = environment == "cutefish-windows"
    craft_store = environment == "cutefish-artcraft-store"
    craft = environment == "cutefish-artcraft" or craft_store
    audacity = environment == "cutefish-audacity"
    reaper = environment == "cutefish-reaper"
    independent_install = craft_store or audacity or reaper
    menus = environment == "cutefish-menus" or craft or audacity or reaper
    native = environment == "cutefish-native" or browser or windows or menus
    wayland = environment in ("lxqt-wayland", "cutefish") or native
    if wayland:
        assert profile == "debian"
        environment = environment.removesuffix("-wayland")
    name = "debian-cutefish-native-chromium" if browser else f"{profile}-{environment}"
    if menus:
        name = "debian-cutefish-native-menus"
    if audacity:
        name = "debian-cutefish-native-audacity"
    if reaper:
        name = "debian-cutefish-native-reaper"
    if craft:
        name = "debian-cutefish-native-artcraft" + ("-store" if craft_store else "")
        editor = os.environ["EDITOR_NAME"]
        import json
        import hashlib
        pins = json.loads(Path("ci/artcraft-pins.json").read_text())
        assert editor in pins
    if craft and not craft_store:
        version = pins[editor]["version"] + "-1"
        build = Path("overlay/opt/luminux-artcraft") / editor / version / editor
        with build.open("rb") as binary:
            digest = hashlib.sha256()
            for block in iter(lambda: binary.read(1024 * 1024), b""):
                digest.update(block)
            private_pins = {(editor, version): digest.hexdigest()}
    if windows:
        name = "debian-cutefish-native-windows"
    if native:
        environment = "cutefish"
        # pgrep -x matches the first 15 bytes of the kernel process name.
        panel = "cutefish-compos"
    else:
        panel = {"cutefish": "lxqt-panel", "lxqt": "lxqt-panel", "xfce": "xfce4-panel", "plasma": "plasmashell"}[environment]
    prefix = f"profile={profile}\nenvironment={environment}\n"
    provision = prefix + Path("tools/apt.sh").read_text() + "\n" + Path("tools/provision.sh").read_text()
    geometry = "1920x1080" if reaper else "1280x720"
    desktop = prefix + f"geometry={geometry}\naudio=on\n" + Path("tools/desktop.sh").read_text()
    if name == "debian-cutefish-native":
        share = PHONE.stat()
        desktop = f"android_files=on\nandroid_identity={share.st_dev}:{share.st_ino}\n" + desktop
    if wayland:
        desktop = "wayland=on\n" + desktop
    if environment == "cutefish":
        desktop = "export LUMINUX_CATALOG_INSTALL=1\n" + desktop
        # Exercise the real desktop session in both shells and both runtimes.
        # The package maintenance copy lacks the adjacent coding modules.
        services = "start_cutefish_services() {"
        assert desktop.count(services) == 1
        desktop = desktop.replace(services, services + """
  entry="$XDG_DATA_HOME/applications/luminux-store.desktop"
  store=$(sed -n 's/^Exec=//p' "$entry")
  test "$store" = /tmp/luminux-store
  test "$(command -v cutefish-system-monitor)" = /tmp/luminux-bin/cutefish-system-monitor
  grep -Fx 'Exec=/tmp/cutefish-system-monitor' "$XDG_DATA_HOME/applications/cutefish-system-monitor.desktop"
  if [ "${native_cutefish:-off}" != on ]; then
    grep -Fx 'Exec=/tmp/cutefish-system-monitor' /tmp/luminux-share/applications/luminux-panel-cutefish-system-monitor.desktop
  fi
  LC_ALL=C gio mime application/vnd.debian.binary-package | head -1 | grep -F luminux-deb.desktop
  python3 - "$store" <<'CHECK_CODING'
import os, runpy, sys
api = runpy.run_path(sys.argv[1])
assert api["DEB"]
if os.path.isfile("/var/lib/luminux-debs/luminux-local-test"):
    local = api["catalog"]()["luminux-local-test"]
    assert local.installed and local.version == "1.0" and local.architecture == "all"
    print("Verified installed local .deb in the session Store", flush=True)
monitor = next(app for app in api["BUILTINS"] if app.id == "system-monitor")
assert api["launch_args"](monitor) == ("/tmp/cutefish-system-monitor", [])
craft = api["artcraft_catalog"]()
assert len(craft) == 10 and all(os.path.isfile(app.icon_path) for app in craft.values())
if os.path.isfile("/usr/bin/anicraft"):
    app = craft["anicraft"]
    assert app.installed and app.can_open
    assert api["launch_args"](app) == ("/usr/bin/gio", ["launch", "/usr/share/applications/ai.storyteller.anicraft.desktop"])
    assert os.path.samefile("/tmp/luminux-bin/anicraft", "/tmp/artcraft_launch.py")
    import subprocess
    subprocess.run(["anicraft", "--version"], timeout=15, check=True)
    with open("/tmp/artcraft.status") as recorded:
        ident, route, state, code, reason = recorded.read().split()
        assert (ident, state, code, reason) == ("anicraft", "exited", "0", "none")
    print("Verified installed AniCraft in the session Store", flush=True)
apps = api["coding_catalog"]()
# Both compatible server receipts have the same user-facing T3 name.
entries = [(app.tool.key, app.name) for app in apps.values()]
assert entries == [
    ("chatgpt", "ChatGPT"), ("claude-desktop", "Claude Desktop"), ("antigravity", "Antigravity"),
    ("freebuff-desktop", "Freebuff Desktop"),
    ("deepseek", "DeepSeek"), ("gemini", "Gemini"), ("grok", "Grok"), ("perplexity", "Perplexity"),
    ("t3", "T3 Code"), ("t3-web", "T3 Code"), ("codex", "OpenAI Codex"),
    ("opencode-desktop", "OpenCode Desktop"), ("agy", "Antigravity CLI"), ("claude", "Claude Code"),
    ("opencode", "OpenCode"), ("freebuff", "Freebuff")], entries
assert all(app.category == "AI" for app in apps.values())
assert all(app.icon_path.startswith("/tmp/coding-icons/") and os.path.isfile(app.icon_path)
           for app in apps.values())
CHECK_CODING
  # No tool is installed on this fixture. Check CLI routing and forwarding
  # without opening a window, running a provider or making any downloads.
  message=$(luminux-store --open coding:codex 2>&1) && exit 1
  test "$message" = "App Store: Install OpenAI Codex from AI first."
  echo "Verified the desktop and terminal Store launchers and sixteen AI entries"
""")
        if not native or browser or windows or menus:
            provision = "include_reef=off\ninclude_windows=off\n" + provision
        else:
            original_start = "  start_cutefish_services\n  /tmp/luminux-client-env cutefish-terminal &"
            assert original_start in desktop
            desktop = desktop.replace(original_start,
                """  start_cutefish_services
  # A stale packaged executable should not handle desktop requests.
  for service in org.cutefish.FileOperations org.cutefish.FileManager org.freedesktop.portal.Desktop; do
    wait_cutefish_service "$service" 10 || { echo "Missing $service"; exit 1; }
  done
  (
    LC_ALL=C
    export LC_ALL
    pactl subscribe | while read -r event; do
      case "$event" in
        *"on sink "*) pactl get-sink-mute luminux >>/tmp/test-mute ;;
      esac
    done
  ) &
  # The nested guest has no PAM account. A service request must fail
  # without opening a guest login prompt or reporting a lock that never
  # happened. The interactive Lock desktop command has a separate test.
  saver=org.freedesktop.ScreenSaver
  if dbus-send --session --print-reply --reply-timeout=3000 --dest=$saver /ScreenSaver $saver.Lock; then
    echo "Guest unexpectedly accepted a Linux lock" >&2
    exit 1
  fi
  dbus-send --session --print-reply --reply-timeout=3000 --dest=$saver /ScreenSaver $saver.GetActive |
      grep -q 'boolean false' || exit 1
  test ! -e /tmp/lock-desktop.request || exit 1
  echo "Verified idle lock rejection in the nested Cutefish guest"
  for service in Dock MenuBar Notification Keyboard1 Launchpad; do
    dbus-send --session --print-reply --reply-timeout=3000 --dest=org.freedesktop.DBus \
      /org/freedesktop/DBus org.freedesktop.DBus.NameHasOwner "string:org.cutefish.$service" |
      grep -q 'boolean true' || { echo "No Cutefish $service service"; exit 1; }
  done
  # Write once in PRoot. The chroot fixture inherits this home and must
  # restore these values without any additional bus calls.
  if [ ! -f "$HOME/saved-proot" ]; then
    dock() {
      dbus-send --session --print-reply --reply-timeout=3000 --dest=org.cutefish.Dock \
        /Dock "org.cutefish.Dock.$1" "$2" >/dev/null || exit 1
    }
    dock setIconSize int32:50
    dock setMagnifiedIconSize int32:72
    dock setGlassTint double:0.75
    dock setMinimizedArea boolean:false
    dock setMinimizeEffect int32:1
  fi
  QT_QPA_PLATFORM=wayland timeout 15 /tmp/luminux-reef --self-test || exit 1
  (
    # Advertise the same Wayland application ID as a Store-launched web
    # app. Exercise its shell integration without visiting a remote site.
    while [ ! -f /tmp/show-web-tile ]; do sleep .2; done
    unset LD_LIBRARY_PATH
    QT_QPA_PLATFORM=wayland timeout 45 python3 - <<'TEST_WEB_TILE'
from pathlib import Path
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QWidget
qt = QApplication(["web-tile-test"])
qt.setDesktopFileName("luminux-coding-freebuff-desktop")
window = QWidget()
window.setWindowTitle("Firefox ESR")
window.resize(300, 120)
window.show()
timer = QTimer()
timer.timeout.connect(lambda: qt.quit() if Path("/tmp/close-web-tile").exists() else None)
timer.start(100)
qt.exec()
TEST_WEB_TILE
  ) &
  (
    while [ ! -f /tmp/show-launchpad ]; do sleep .2; done
    dbus-send --session --print-reply --reply-timeout=3000 --dest=org.cutefish.Launchpad \
      /Launchpad org.cutefish.Launchpad.show >/dev/null || exit 1
    while [ ! -f /tmp/reef-import ]; do sleep .2; done
    cutefish-filemanager "$HOME/Mac Downloads/Reef fixture.DmG"
    while [ ! -f /tmp/reef-test ]; do sleep .2; done
    unset LD_LIBRARY_PATH
    app="$HOME/Applications/ReefFixture.app"
    cp -R /tmp/ReefFixture.app "$HOME/Applications/"
    python3 /tmp/darwin_runtime.py inspect "$HOME/Applications/CotEditor.app" || exit 1
    test ! -e "$HOME/.luminux-darwin" || exit 1
    /usr/bin/reef --list-missing "$app" || :
    result=0
    timeout 15 python3 - "$app" <<'TEST_REEF' || result=$?
from pathlib import Path
import runpy, sys
from PyQt6.QtWidgets import QApplication
qt = QApplication(["reef-test"])
sys.path.insert(0, "/tmp")
reef = runpy.run_path("/tmp/luminux-reef")
command, _ = reef["reef_command"](Path(sys.argv[1]), [])
sys.exit(reef["run_reef"](command, reef["graphics"]()[1]))
TEST_REEF
    echo "Reef ARM64 bundle exit $result"
    echo "$result" > /tmp/reef-result
  ) &
  /tmp/luminux-client-env cutefish-terminal &""")
    if windows:
        desktop = desktop.replace("  start_cutefish_services\n  /tmp/luminux-client-env cutefish-terminal &",
            """  start_cutefish_services
  (
    while [ ! -f /tmp/windows-test ]; do sleep .25; done
    unset LD_LIBRARY_PATH
    result=0
    timeout 420 python3 -u /tmp/check-windows-guest.py || result=$?
    echo "Windows apps test exit $result"
    echo "$result" > /tmp/windows-result.tmp
    mv /tmp/windows-result.tmp /tmp/windows-result
  ) &
  /tmp/luminux-client-env cutefish-terminal &""")
    if craft_store:
        # Inspect the compositor side of the connection without changing
        # the launcher's stderr handling or replacing the installed client.
        command = 'exec /tmp/cutefish-compositor --no-drm'
        assert desktop.count(command) == 1
        desktop = desktop.replace(command, 'export WAYLAND_DEBUG=server\n      exec 2>/tmp/artcraft-wire\n      ' + command)
    if reaper:
        desktop = "export LUMINUX_MENU_TRACE=1\n" + desktop
    if menus and not craft and not audacity and not reaper:
        desktop = desktop.replace("  start_cutefish_services\n  /tmp/luminux-client-env cutefish-terminal &",
            "  start_cutefish_services\n  WAYLAND_DEBUG=client /tmp/luminux-client-env cutefish-terminal 2>/tmp/menu-terminal.trace &")
    if native:
        desktop = "native_cutefish=on\ncutefish_direct=on\nrefresh=120\n" + desktop
        # Exercise GLES readback on llvmpipe without declaring it a GPU.
        # Only this disposable guest receives the software test override.
        desktop = "export LUMINUX_TEST_PBO=1\n" + desktop
        # Force both Zink attempts against the CPU-only runner. They must
        # fail. Only this test explicitly requests a fresh software launch.
        attempt = '  if [ "$cf_mode" = zink ]; then\n    start_gpu_shell || gpu_start_failed 92'
        assert desktop.count(attempt) == 1
        desktop = desktop.replace(attempt, """
  if [ "$gpu" = off ]; then
    cf_mode=zink
    cf_reason=verified
    if start_gpu_shell; then echo "Unexpected hardware on CPU runner"; exit 1; fi
    test "$cf_reason" = synchronized && test ! -e /tmp/clients.status || exit 1
    echo "Rejected both CPU-backed Zink attempts before starting any apps"
    cf_mode=software
    cf_reason=failed
  fi
""" + attempt)
        if name == "debian-cutefish-native":
            # Exercise real clients with the private GLVND pair in BOTH
            # runtimes. Keep the session explicitly CPU and its ICD restricted
            # to Lavapipe. D3D_ALWAYS_SOFTWARE permits that device in Zink
            # without preselecting EGL's software frontend.
            end = 'exec "$@"\nCLIENT_ENV'
            assert desktop.count(end) == 1
            desktop = desktop.replace(end, r"""
if [ "$driver $gl" = "software disabled" ]; then
    unset LIBGL_ALWAYS_SOFTWARE
    export __EGL_VENDOR_LIBRARY_FILENAMES=/tmp/luminux-egl.json
    export D3D_ALWAYS_SOFTWARE=1 MESA_LOADER_DRIVER_OVERRIDE=zink GALLIUM_DRIVER=zink
    export NODEVICE_SELECT=1 MESA_VK_WSI_DEBUG=sw,noshm LIBGL_KOPPER_DRI2=true
fi
""" + end)
        if audacity or name == "debian-cutefish-native":
            # Check a real client on the inner display, independently of
            # the compositor renderer. Software must never qualify as Zink.
            ready = '  : > /tmp/native-cutefish.ready'
            assert desktop.count(ready) == 1
            desktop = desktop.replace(ready, ready + r"""
  (
    unset LD_LIBRARY_PATH
    # Exercise a rejected first swap as well as a bad repaint, then
    # require a fresh client to present both frames on the same shell.
    for phase in first second; do
      if [ "$phase" = first ]; then frame=1; else frame=2; fi
      status=0
      timeout -k 1 10 /tmp/luminux-client-env /tmp/luminux-client-gl "--blank-$phase" 2>/tmp/egl.trace || status=$?
      if [ "$status" != 10 ]; then cat /tmp/egl.trace; exit 1; fi
      grep -Fx "Cutefish rejected EGL frame $frame after swap (clear frame)" /tmp/egl.trace
    done
    result=$(timeout -k 1 10 /tmp/luminux-client-env /tmp/luminux-client-gl)
    test "$result" = unverified
    grep -Eq '^software (disabled|missing|vk-failed)$' /tmp/clients.status
    # Exercise the retry settings with Debian's actual Zink driver. Even
    # two good frames via Lavapipe must never count as hardware.
    (
      set -- /usr/share/vulkan/icd.d/lvp*.json
      test -f "$1"
      export VK_DRIVER_FILES="$1" VK_ICD_FILENAMES="$1" NODEVICE_SELECT=1 MESA_VK_WSI_DEBUG=sw,noshm
      enable_zink
      sync_zink
      # Mesa filters out CPU devices unless explicitly requested, as in
      # read-frame.py. This scope is confined to the CI negative control.
      export LIBGL_ALWAYS_SOFTWARE=1
      result=$(timeout -k 1 15 /tmp/luminux-client-gl 2>/tmp/egl.trace) || { cat /tmp/egl.trace; exit 1; }
      grep -Ei '^Cutefish client GL renderer: .*zink.*(llvmpipe|lavapipe)' /tmp/egl.trace
      test "$result" = unverified
      echo "Verified synchronized Zink presentation over Lavapipe and rejected it as hardware"
      if [ -s /tmp/libEGL_luminux.so.0 ]; then
        for phase in first second; do
          if [ "$phase" = first ]; then frame=1; else frame=2; fi
          rc=0
          timeout -k 1 15 /tmp/luminux-client-vk "--blank-$phase" 2>/tmp/vk.trace || rc=$?
          cat /tmp/vk.trace
          test "$rc" = 10
          grep -Fx "Cutefish rejected Vulkan frame $frame after present (status 4)" /tmp/vk.trace
        done
        result=$(timeout -k 1 15 /tmp/luminux-client-vk)
        test "$result" = unverified
        echo "Verified native Vulkan patterns, rejected empty swaps and CPU hardware claims"
        unset LIBGL_ALWAYS_SOFTWARE __EGL_VENDOR_LIBRARY_FILENAMES
        export D3D_ALWAYS_SOFTWARE=1
        rc=0
        timeout -k 1 15 /tmp/luminux-client-gl 2>/tmp/stock.trace || rc=$?
        echo "Debian EGL control (exit $rc)"
        cat /tmp/stock.trace
        # A distro update that corrects this can also pass. Timeouts,
        # broken libraries and unrelated failures are never a valid control.
        if [ "$rc" = 10 ]; then
          grep -F 'after swap (clear frame)' /tmp/stock.trace
        else
          test "$rc" = 0
        fi
        unset ZINK_DEBUG MESA_SHADER_CACHE_DISABLE
        result=$(timeout -k 1 15 /tmp/luminux-client-env /tmp/luminux-client-gl 2>/tmp/egl.trace) || { cat /tmp/egl.trace; exit 1; }
        cat /tmp/egl.trace
        grep -Fx 'Cutefish EGL window driver: zink' /tmp/egl.trace
        grep -Ei '^Cutefish client GL renderer: .*zink.*(llvmpipe|lavapipe)' /tmp/egl.trace
        test "$result" = unverified
        echo "Private EGL Kopper verified on shared-memory Wayland, CPU control only"
      fi
    )
    rm /tmp/egl.trace
    echo "Verified blank first and second frame rejection, two good EGL frames and software detection"
  )
  : > /tmp/native-probes.done
""")

    def stage_bridge(directory):
        for module in ("darwin_bundle.py", "darwin_runtime.py", "darwin_setup.py", "darwin_install.py"):
            shutil.copyfile(Path("app/src/main/assets") / module, directory / module)
        if wayland:
            shutil.copy("bridge/luminux-wl", directory)
        if native:
            if windows:
                stage_windows_apps(directory)
            elif not browser and not menus:
                stage_arm64_app(directory)
            if name == "debian-cutefish-native":
                for library in ("libEGL_luminux.so.0", "libgallium-luminux.so"):
                    shutil.copyfile(Path("bridge") / library, directory / library)
                    (directory / library).chmod(0o500)
            compositor = directory / "cutefish-compositor"
            shutil.copyfile("bridge/cutefish-compositor", compositor)
            compositor.chmod(0o700)
            for client in ("menu_integration.py", "electron_controls.py", "luminux-menu-gtk3.so",
                           "luminux-menu-qt5.so", "luminux-menu-qt6.so", "luminux-audacity-ipc.so", "reaper_luminux.so", "luminux-client-vk","luminux-client-gl"):
                source = Path("app/src/main/assets" if client.endswith(".py") else "bridge")
                shutil.copyfile(source / client, directory / client)
                (directory / client).chmod(0o500)
        if environment == "cutefish":
            for tool in ("cutefish-settings", "cutefish-filemanager", "cutefish-system-monitor"):
                shutil.copyfile(Path("bridge") / tool, directory / tool)
                (directory / tool).chmod(0o700)
            shutil.copytree("app/src/main/assets/coding-icons", directory / "coding-icons")
            shutil.copytree("app/src/main/assets/artcraft-icons", directory / "artcraft-icons")
            shutil.copyfile("app/src/main/assets/artcraft.py", directory / "artcraft.py")
            shutil.copyfile("app/src/main/assets/deb_installer.py", directory / "deb_installer.py")
            shutil.copyfile("app/src/main/assets/brave.svg", directory / "brave.svg")
            shutil.copyfile("app/src/main/assets/reaper_runtime.py", directory / "luminux-reaper-runtime")
            (directory / "luminux-reaper-runtime").chmod(0o500)
            for module in ("reaper_store.py", "artcraft_launch.py", "coding_tools.py", "coding_sources.py", "coding_t3.py", "coding_firefox.py", "coding_desktop.py", "coding_chat.py"):
                shutil.copyfile(Path("app/src/main/assets") / module, directory / module)
                (directory / module).chmod(0o500)
            if craft_store:
                from check_artcraft_store import stage_download
                stage_download(directory, os.environ.get("ARTCRAFT_PUBLISHER_ONLY") == "1")
            elif craft:
                # Pin only this job's build in the disposable launcher. Do not
                # relax the ownership or digest checks inside PRoot or chroot.
                path = directory / "artcraft_launch.py"
                temporary = path.read_text().replace("PRIVATE_PINS = {}", f"PRIVATE_PINS = {private_pins!r}")
                path.unlink()
                path.write_text(temporary)
                path.chmod(0o500)
            for asset, launcher in (("defaults", "defaults"), ("chromium", "browser"), ("store", "store"), ("reef", "reef"), ("windows", "windows")):
                staged = directory / ("luminux-" + launcher)
                shutil.copyfile(f"app/src/main/assets/cutefish-{asset}.py", staged)
                staged.chmod(0o700)

    guest = Path("/tmp/guest")
    home = guest / "home/luminux"
    home.mkdir(parents=True, exist_ok=True)
    marker = home / f"saved-{uuid.uuid4()}"
    marker.write_text(name)
    proot = ["proot/src/proot", "--kill-on-exit", "-r", guest, "-w", "/"]
    for mount in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
        proot.extend(["-b", "/" + mount])
    shell = ["/usr/bin/env", "-i", "HOME=/home/luminux", "SHELL=/bin/sh",
             "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "LANG=C.UTF-8",
             "TERM=xterm-256color", "/bin/sh"]
    if name == "debian-xfce":
        # Simulate a lapdock reader which returns at a different mount
        # path. Run the desktop's actual PRoot with app-owned placeholders.
        folders = "Documents Downloads Music Movies Videos Pictures".split()
        guard = """for folder in Documents Downloads Music Movies Videos Pictures; do
  [ -d "/home/luminux/$folder" ] && [ -w "/home/luminux/$folder" ] || exit 125
done
"""
        with tempfile.TemporaryDirectory() as scratch:
            media = Path(scratch) / "first"
            media.mkdir()
            for entry in folders:
                (home / entry).mkdir(mode=0o500)
                (media / entry).mkdir()

            def portable(path, script):
                args = [*proot, "-i", "1000:1000"]
                for entry in folders:
                    args.extend(["-b", str(path / entry) + ":/home/luminux/" + entry])
                return subprocess.run([*args, *shell, "-ec", guard + script], timeout=15).returncode

            assert portable(media, "echo saved > /home/luminux/Documents/note") == 0
            returned = media.rename(Path(scratch) / "reattached")
            assert portable(media, "exit 33") == 125
            assert portable(returned, 'test "$(cat /home/luminux/Documents/note)" = saved') == 0
            for entry in folders:
                (home / entry).rmdir()
            print("Verified six PRoot Home binds, refusal during removal and reopen at a changed path", flush=True)

    with tempfile.TemporaryDirectory() as stage:
        # A wrong import profile must fail before the package manager or
        # display server can run, even when the guest has valid packages.
        other = "ubuntu" if profile == "debian" else "debian"
        for script in (provision, desktop):
            mismatch = script.replace(f"profile={profile}", f"profile={other}", 1)
            result = subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", mismatch],
                                    timeout=10, stderr=subprocess.PIPE)
            assert result.returncode == 64 and b"does not match" in result.stderr, result.stderr
        # Exercise the guest installer with hard links denied as on Android.
        shutil.copyfile("luminux-apt.so", Path(stage) / "luminux-apt.so")
        if environment == "cutefish":
            shutil.copyfile("app/src/main/assets/cutefish-chromium.py", Path(stage) / "cutefish-chromium.py")
            shutil.copyfile("app/src/main/assets/cutefish-store.py", Path(stage) / "cutefish-store.py")
            for asset in ("brave.svg", "COPYING-WhiteSur.txt"):
                shutil.copyfile(Path("app/src/main/assets") / asset, Path(stage) / asset)
            for tool in ("cutefish-settings", "cutefish-filemanager", "cutefish-system-monitor"):
                shutil.copyfile(Path("bridge") / tool, Path(stage) / tool)
        subprocess.run([sys.executable, "-u", "tools/check-apt-links.py",
                        *proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", provision],
                       check=True, timeout=1200)
        if environment == "cutefish":
            monitor = guest / "opt/luminux-cutefish/current/usr/bin/cutefish-system-monitor"
            assert monitor.read_bytes() == Path("bridge/cutefish-system-monitor").read_bytes()
            # The panel launch test must still work after an APK upgrade,
            # even when the copy left in an old guest can no longer start.
            monitor.write_text("#!/bin/sh\nexit 42\n")
            included = native and not browser and not windows and not menus
            for member in ("usr/bin/wine", "var/lib/luminux-windows/managed",
                           "usr/share/wine/mono/wine-mono-11.3.0/support/winemono-support.msi"):
                assert (guest / member).is_file() == included, member
            print("Verified Cutefish setup with Windows Apps", "enabled" if included else "disabled", flush=True)
        if reaper:
            assert not (guest / "home/luminux/.local/share/luminux-store/reaper/current").exists()
        elif audacity:
            assert not (guest / "usr/bin/audacity").exists()
        elif craft_store:
            # Install only through the running Store in each runtime.
            assert not (guest / "usr/bin" / editor).exists()
        elif craft:
            shutil.copyfile("app/src/main/assets/artcraft.py", Path(stage) / "artcraft.py")
            install = Path("tools/apt.sh").read_text() + f"\nlive_store install-artcraft-{editor}"
            subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", install],
                           check=True, timeout=1450)
            assert (guest / "usr/bin" / editor).is_file()
            shutil.copytree("overlay/opt/luminux-artcraft", guest / "opt/luminux-artcraft")
        elif menus:
            # Exercise local .deb review, digest verification and the genuine
            # APT worker using the signed ARM64 version of the Geany editor.
            for asset in ("cutefish-store.py", "deb_installer.py"):
                shutil.copyfile(Path("app/src/main/assets") / asset, Path(stage) / asset)
            install = Path("tools/apt.sh").read_text() + r"""
cd /tmp
store_configure
install_apt --no-install-recommends geany-common l3afpad python3-gi gir1.2-gtk-3.0 tea qtwayland5 featherpad qt6-wayland gnome-text-editor \
    libreoffice-writer libreoffice-calc libreoffice-gtk3 firefox-esr chromium libsecret-1-0 libxss1 libxtst6 libxkbfile1
apt-get download geany
python3 -I - <<'PY_DEB'
import runpy
from pathlib import Path
api = runpy.run_path("/tmp/deb_installer.py")
review, staged = api["prepare"](next(Path("/tmp").glob("geany_*_arm64.deb")))
print("Local package reviewed", review)
api["publish"](staged, review.digest).replace(api["INBOX"])
PY_DEB
digest=$(sha256sum /tmp/luminux-local.deb | cut -d' ' -f1)
live_store "install-debfile-$digest"
test -e /var/lib/luminux-debs/geany
"""
            subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", install],
                           check=True, timeout=720)
        if environment == "cutefish" and not browser and not windows and not menus:
            if not native:
                assert not (guest / "usr/bin/reef").exists()
                store = Path("tools/apt.sh").read_text() + '\nlive_store install-cutefish-reef'
                subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", store],
                               check=True, timeout=500)
            assert (guest / "usr/bin/reef").is_file()
            assert (guest / "var/lib/luminux-reef/managed").is_file()
            if not native and not darling:
                # Start with the same package worker as Android. Both desktop
                # runtimes below must rediscover the actual publisher launcher.
                with tempfile.TemporaryDirectory() as private:
                    for asset in ("cutefish-store.py", "artcraft.py"):
                        shutil.copyfile(Path("app/src/main/assets") / asset, Path(private) / asset)
                    install = Path("tools/apt.sh").read_text() + '\nlive_store install-artcraft-anicraft'
                    subprocess.run([*proot, "-0", "-b", private + ":/tmp", *shell, "-ec", install],
                                   check=True, timeout=300)
                    assert (guest / "usr/bin/anicraft").is_file()
                with tempfile.TemporaryDirectory() as private:
                    for asset in ("cutefish-store.py", "deb_installer.py"):
                        shutil.copyfile(Path("app/src/main/assets") / asset, Path(private) / asset)
                    install = Path("tools/apt.sh").read_text() + r"""
mkdir -p /tmp/fixture/DEBIAN
chmod 0755 /tmp/fixture/DEBIAN
printf '%s\n' 'Package: luminux-local-test' 'Version: 1.0' 'Architecture: all' \
    'Maintainer: Test <test@example.org>' 'Description: Local package' > /tmp/fixture/DEBIAN/control
dpkg-deb --build --root-owner-group /tmp/fixture /tmp/luminux-local.deb
digest=$(sha256sum /tmp/luminux-local.deb | cut -d' ' -f1)
live_store "install-debfile-$digest"
"""
                    subprocess.run([*proot, "-0", "-b", private + ":/tmp", *shell, "-ec", install],
                                   check=True, timeout=180)
                    assert (guest / "var/lib/luminux-debs/luminux-local-test").is_file()
    if browser:
        if shared:
            # Keep a reproducible, independently pinned binary in the shared-PID job.
            subprocess.run(["bash", "tools/check-brave.sh"], check=True)
        with tempfile.TemporaryDirectory() as stage:
            shutil.copyfile("luminux-apt.so", Path(stage) / "luminux-apt.so")
            if not shared:
                check_brave_row(proot, shell, False)
                # Android's cache propagates setgid into the app's private /tmp.
                Path(stage).chmod(0o2700)
                shutil.copyfile("app/src/main/assets/cutefish-store.py", Path(stage) / "cutefish-store.py")
                brave = Path("tools/apt.sh").read_text() + r"""
(
    umask 022
    mkdir -p /tmp/legacy/DEBIAN
    printf '%s\n' 'Package: permissions-probe' 'Version: 1' 'Architecture: arm64' \
        'Maintainer: Test <test@example.com>' 'Description: Cache permissions test' >/tmp/legacy/DEBIAN/control
    test "$(stat -c %a /tmp/legacy/DEBIAN)" = 2755
    if dpkg-deb --build /tmp/legacy /tmp/legacy.deb 2>/tmp/legacy-error; then exit 1; fi
    grep 'control directory has bad permissions' /tmp/legacy-error
)
(
    umask 077
    export LUMINUX_APT_CACHE=1
    live_store install-brave-browser > /tmp/results
)
cat /tmp/results
test "$(grep '^LUMINUX_STORE_BRAVE_' /tmp/results | cut -d_ -f4 | xargs)" = "REPO DOWNLOAD PACKAGE INSTALL VERIFY"
test ! -e /tmp/luminux-cache-1.go
test "$(stat -c %a /tmp)" = 2700
test "$(stat -c %a /opt/brave.com/brave)" = 755
test "$(stat -c %a /usr/share/applications/brave-browser.desktop)" = 644
echo 'Verified Brave with Android cache permissions and restrictive umask'
test -x /usr/bin/brave-browser
test -f /var/lib/luminux-brave/managed
test ! -s /var/lib/luminux-brave/versions
test ! -e /opt/brave.com/brave/chrome-sandbox
test ! -e /var/lib/dpkg/info/brave-browser.postinst
if grep -r 's3.brave.com' /etc/apt/sources.list.d; then exit 1; fi
if dpkg-query -W -f='${Depends}' brave-browser | grep -w brave-keyring; then exit 1; fi
# Held packages should not contact the vendor. A vendor outage leaves the
# installed browser intact and permits the ordinary job to finish indexing.
curl() { touch /tmp/tried-brave; return 22; }
apt-mark hold brave-browser
brave_sync check
test ! -e /tmp/tried-brave
apt-mark unhold brave-browser
brave_sync update
test -f /tmp/tried-brave
test -x /opt/brave.com/brave/brave
apt-get -q check
"""
                subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", brave],
                               check=True, timeout=600)
                check_brave_row(proot, shell, True)
            install = Path("tools/apt.sh").read_text() + '\ninstall_store_package "$1"\n'
            subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", install,
                            "luminux-install", "chromium"], check=True, timeout=420)
            if shared:
                subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec", install,
                                "luminux-install", "firefox-esr"], check=True, timeout=420)
            with (guest / "usr/lib/chromium/chromium").open("rb") as binary:
                header = binary.read(20)
            assert header[:6] == b"\x7fELF\x02\x01" and header[18:20] == b"\xb7\0"
            print("Verified Chromium ELF64 AArch64 executable", flush=True)
            validate = r"""
import os, runpy
from pathlib import Path
bin_dir = Path('/opt/luminux-cutefish/current/usr/bin')
store = runpy.run_path(str(bin_dir / "luminux-store"))
launcher = str(bin_dir / "luminux-chromium")
app = store["repository"]("chromium")[0]
assert app.id == "chromium" and app.architecture == "arm64" and app.installed
assert store["launch_args"](app) == (launcher, [])
browser = runpy.run_path(launcher)
assert browser["arm64"](browser["BROWSERS"]["chromium"].path)
assert browser["arm64"](browser["BROWSERS"]["brave-browser"].path)
if Path("/var/lib/luminux-brave/managed").is_file():
    app = store["catalog"]()["brave-browser"]
    assert app.category == "Internet" and app.installed and app.can_open
    assert store["launch_args"](app) == (str(bin_dir / "luminux-browser"), ["--browser=brave-browser"])
assert browser["standard_args"](["--no-sandbox", "--disable-gpu-sandbox", "--disable-seccomp-filter-sandbox",
                                 "--user-data-dir=/home/luminux", "javascript:bad",
                                 "https://example.org", "--incognito"]) == ["https://example.org", "--incognito"]
from unittest.mock import patch
import sys
with patch.dict(store["launch_args"].__globals__, installed_packages=lambda: set(store["BROWSERS"]),
                launcher_for=lambda name: "simulated.desktop"):
    apps = store["catalog"]()
    for key in store["BROWSERS"]:
        if key != "chromium":
            assert store["launch_args"](apps[key]) == (str(bin_dir/"luminux-browser"), ["--browser="+key])
api = browser["main"].__globals__
assert os.geteuid() != 0
# Exercise the actual picker and the resulting desktop associations.
with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME="/tmp/choice"):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QComboBox, QPushButton
    qt = QApplication(["browser-picker-test"])
    choice = "brave-browser" if Path("/var/lib/luminux-brave/managed").exists() else "firefox-esr"
    def set_default():
        dialog = qt.activeModalWidget()
        combo = dialog.findChild(QComboBox)
        combo.setCurrentIndex(combo.findData(choice))
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Set default").click()
    QTimer.singleShot(0, set_default)
    QTimer.singleShot(10000, qt.quit)
    sys.argv = [launcher, "--choose"]
    assert browser["main"]() == 0
    assert [api["mime"](kind) for kind in api["WEB_TYPES"]] == [choice]*3
    assert api["default_browser"](api["installed_browsers"]()) == choice
    print("Verified browser picker and persistent HTTP, HTTPS and HTML defaults",choice)
assert not any("sandbox" in flag for flag in api["WAYLAND"] + api["ANGLE"])
assert "--disable-gpu" not in api["WAYLAND"] + api["ANGLE"]
for route in ("software", "retry", "vulkan"):
    flags = api["graphics_args"](route, False)
    assert "--gpu-sandbox-failures-fatal" in flags
    assert ("--gpu-sandbox-start-early" in flags) == (route != "vulkan")
    assert ("--disable-gpu" in flags) == (route != "vulkan")
    assert not {"--no-sandbox", "--disable-gpu-sandbox", "--ignore-gpu-blocklist"}.intersection(flags)
assert set(api["BROWSERS"]) == set(store["BROWSERS"])
calls = []
def capture(b, args, env, route):
    calls.append((b.family,args,route,env))
    return "", "ok"
def unexpected(*args):
    raise AssertionError("Unexpected prompt or unsafe retry")
api["run"] = capture
api["prompt"] = api["temporary"] = unexpected
sys.argv = [launcher, "--no-sandbox"]
assert browser["main"]() == 0 and calls[-1][:3] == ("chromium", [], "software")
api["gpu_candidate"] = lambda: True
os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
os.environ["CHROME_DEVEL_SANDBOX"] = "/untrusted"
api["arm64"] = lambda path: True
for key in api["BROWSERS"]:
    sys.argv = [launcher, "--browser="+key, "--disable-gpu-sandbox"]
    assert browser["main"]() == 0
    fam, args, route, env = calls[-1]
    assert fam == api["BROWSERS"][key].family and args == [] and route == "vulkan"
    assert env["VK_DRIVER_FILES"] == "/tmp/guest-vk.json" and "GALLIUM_DRIVER" not in env
    assert "--use-angle=vulkan" in api["ANGLE"] and "--disable-software-rasterizer" in api["ANGLE"]
    assert "--disable-gpu-compositing" not in api["ANGLE"]
    assert "LIBGL_ALWAYS_SOFTWARE" not in env and "CHROME_DEVEL_SANDBOX" not in env
sys.argv = [launcher, "--browser=/tmp/untrusted"]
assert browser["main"]() == 64
sys.argv = [launcher]
calls.clear()
def gpu_failure(*args):
    capture(*args)
    return ("GPU failed", "gpu") if len(calls)==1 else ("", "ok")
api["run"] = gpu_failure
assert browser["main"]() == 0 and [c[2] for c in calls]==["vulkan","vulkan"]
assert calls[1][-1]["VK_DRIVER_FILES"] == "/tmp/guest-vk.json"
assert calls[1][-1]["MESA_SHADER_CACHE_DISABLE"] == "true"
# The session-only Store module supplies the allowlist. Exercise app routing
# with a local fixture, no external site or account is needed.
from types import SimpleNamespace
service = SimpleNamespace(CHAT_URLS={"deepseek": "https://chat.deepseek.com/"})
sample = "https://example.org/login?code=a%2Bz&state=x%26y#intact"
local = "http://127.0.0.1:3773"
t3 = SimpleNamespace(browser_target=lambda url: "" if url == local else None)
windows = []
apps = SimpleNamespace(launch=lambda key, target: windows.append((key, target)) or 0)
with patch.dict(sys.modules, coding_tools=service, coding_t3=t3, coding_firefox=apps), patch.dict(
        os.environ, LUMINUX_PIDS="private", LUMINUX_BROWSER_NS="ready", BROWSER="ignored"), patch.dict(
        api, installed_browsers=lambda: {"chromium": "Chromium", "brave-browser": "Brave"},
        mime=lambda kind: "chromium", select_browser=unexpected,
        login=lambda target: api["route_link"](target)):
    calls.clear()
    for bad in (["--ai"], ["--ai=deepseek"], ["--ai", "https://example.org/"], ["--ai", "unknown"],
                ["--ai", "deepseek", "--no-sandbox"], ["--browser=brave-browser", "--ai", "deepseek"],
                ["--login"], ["--login", sample, "--incognito"], ["--t3", "file:///etc/passwd"],
                ["--login", "--no-sandbox"], ["--choose", "anything"], ["--browser=chromium","--login",sample]):
        sys.argv = [launcher, *bad]
        assert browser["main"]() == 64, bad
    for bad in ("http://site.test", "http://localhost.site.test", "javascript:alert(1)", "file:///etc/passwd",
                "https://name:pass@site.test", "https://site.test:99999", "https://x\@site.test",
                "https://site.test/\n", "https://", "https://site.test/ --no-sandbox", "https://x/"+"a"*33000):
        sys.argv = [launcher, "--login", bad]
        assert browser["main"]() == 64
    assert not calls
    sys.argv = [launcher, "--ai", "deepseek"]
    with patch.object(os, "geteuid", return_value=0):
        assert browser["main"]() == 64 and not calls
    assert not windows
    assert browser["main"]() == 0 and not calls
    assert windows.pop() == ("deepseek", service.CHAT_URLS["deepseek"])
    sys.argv = [launcher, "--t3", local]
    assert browser["main"]() == 0 and not calls
    assert windows.pop() == ("t3", local)
    os.environ["LUMINUX_PIDS"] = "shared"
    with patch.dict(api, mime=lambda kind: "brave-browser"):
        for operation,target in (("--login",sample), ("--login","http://[::1]:8080/")):
            sys.argv = [launcher, operation, target]
            assert browser["main"]() == 0
            assert calls[-1][:2] == ("brave",[target])
    sys.argv = [launcher, "--login", sample]
    with patch.dict(api, installed_browsers=lambda: {"firefox-esr":"Firefox ESR"},
                    mime=lambda kind: "firefox-esr"), patch.object(api["subprocess"], "run") as firefox:
        firefox.return_value.returncode = 0
        assert browser["main"]() == 0
        assert firefox.call_args.args[0] == ["/usr/bin/firefox-esr", sample]
    def cancel(installed, selected, reason):
        assert reason == "sandbox failure"
        return ""
    with patch.dict(api, run=lambda *args: ("sandbox failure", "sandbox"), select_browser=cancel):
        assert browser["main"]() == 1
        sys.argv = [launcher, "--ai", "deepseek"]
        apps.launch = lambda *args: 1
        assert browser["main"]() == 1
        assert not Path("/tmp/luminux-ai-deepseek.request").exists()
sys.argv = [launcher]
api["run"] = lambda *args: ("sandbox failure", "sandbox")
api["prompt"] = lambda *args: 0
assert browser["main"]() == 1
api["run"] = lambda *args: ("profile failure", "error")
api["prompt"] = lambda *args: 2
assert browser["main"]() == 1
assert not Path("/tmp/luminux-browser.request").exists()
api["prompt"] = lambda *args: 1
assert browser["main"]() == 1 and not Path("/tmp/luminux-browser.request").exists()
sys.argv = [launcher, "--browser=brave-browser"]
assert browser["main"]() == 1 and not Path("/tmp/luminux-brave.request").exists()
print("Verified Cutefish-only browser routing, privacy, sandbox-first arguments and protected GPU retry")
"""
            subprocess.run([*proot, "-i", "1000:1000", "-b", stage + ":/tmp", *shell,
                            "-ec", "python3 - <<'PY'\n" + validate + "\nPY"], check=True, timeout=60)
    elif environment == "cutefish":
        # Run the same offline backend as the GUI, under the desktop user.
        with tempfile.TemporaryDirectory() as stage:
            checks = """
                set -eu
                export XDG_DATA_HOME=/tmp/user-data
                store=/opt/luminux-cutefish/current/usr/bin/luminux-store
                mkdir -p "$XDG_DATA_HOME/applications"
                file="$XDG_DATA_HOME/applications/luminux-store-qps.desktop"
                echo user > "$file"
                if "$store" --install qps; then exit 1; fi
                grep -Fx user "$file"
                rm "$file"
                if "$store" --remove calculator; then exit 1; fi
                if "$store" --install ../invalid; then exit 1; fi
                for app in featherpad qps qalculate-qt sgt-solo sgt-net sgt-mines sgt-flood sgt-fifteen sgt-bridges; do
                    "$store" --install "$app"
                    dir="$XDG_DATA_HOME/luminux-store/$app"
                    test -x "$dir/app"
                    cmp "$dir/app" "/opt/luminux-cutefish/current/store/$app/app"
                    entry="$XDG_DATA_HOME/applications/luminux-store-$app.desktop"
                    grep -Fx "Exec=$store --open $app" "$entry"
                    "$store" --remove "$app"
                    test ! -e "$entry" && test ! -e "$dir"
                done
                "$store" --install qps
                echo user >> "$file"
                if "$store" --remove qps; then exit 1; fi
                grep -Fx user "$file"
                echo 'Verified all nine offline installs, launchers, removal and foreign file preservation'
            """
            subprocess.run([*proot, "-i", "1000:1000", "-b", stage + ":/tmp", *shell, "-ec", checks],
                           check=True, timeout=120)
    perl = guest / "usr/bin/perl"
    alias = guest / "usr/bin/perlthanks"
    tool = guest / "usr/bin/perlbug"
    assert perl.is_file() and os.access(perl, os.X_OK)
    assert alias.is_file() and tool.is_file() and not alias.is_symlink()
    assert not alias.samefile(tool) and alias.read_bytes() == tool.read_bytes()
    assert os.access(alias, os.X_OK)
    if environment == "cutefish" and not native:
        # Upgrade the managed link left by the previous APK. The native
        # shell fixture covers a fresh Home and chroot reuses each result.
        for launcher in ("luminux-store.desktop", "cutefish-system-monitor.desktop"):
            entry = home / ".local/share/applications" / launcher
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.symlink_to("/opt/luminux-cutefish/current/launchers/" + launcher)
    if browser:
        # Model an APK upgrade. Store and browser tests must use the session
        # copies even if the disposable guest still has an older launcher.
        for exe in ("luminux-browser", "luminux-chromium", "luminux-store"):
            (guest / "opt/luminux-cutefish/current/usr/bin" / exe).write_text("#!/bin/sh\nexit 42\n")
    if native and not browser and not windows and not menus:
        # A stale Files executable in an existing install must not shadow
        # the APK's current one. Keep a real file behind the test favorite.
        for tool in ("cutefish-settings", "cutefish-filemanager"):
            (guest / "opt/luminux-cutefish/current/usr/bin" / tool).write_text("#!/bin/sh\nexit 42\n")
        (home / "Studio Files").mkdir()
        (home / "Studio Files/Notes.txt").write_text("Keep my notes.\n")
        (home / "Android").mkdir(exist_ok=True)
        (home / "Android/Transfer.txt").write_text("Keep the file exchange separate.\n")
        (guest / "mnt/Android").mkdir(mode=0o700)
        (home / "Projects").mkdir()
        (home / "Mac Downloads").mkdir()
        shutil.copyfile(Path(os.environ["RUNNER_TEMP"]) / "CotEditor.dmg",
                        home / "Mac Downloads/Reef fixture.DmG")
        (home / "Pictures").mkdir(exist_ok=True)
        Image.new("RGB", (240, 144), (26, 183, 88)).save(home / "Pictures/Lake view.png")
        config = home / ".config/cutefish/filemanager.conf"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("[Sidebar]\nfavorites=file:///home/luminux, file:///home/luminux/Desktop, "
                          "file:///home/luminux/Projects\n")
    original = (guest / "etc/passwd").read_bytes()
    if independent_install:
        # Snapshot the provisioned guest BEFORE any UI operations. Each
        # runtime must obtain its own package and editor independently.
        clean = guest.with_name("store-clean-" + uuid.uuid4().hex)
        subprocess.run(["cp", "-a", "--reflink=auto", guest, clean], check=True)
    # Exercise PRoot's AF_UNIX path translation with an Android-length
    # private directory, particularly Chromium's profile singleton socket.
    with tempfile.TemporaryDirectory() as scratch:
        session = Path(scratch)
        if browser:
            size = len(f"/data/user/0/app.luminux.android/files/display-{uuid.uuid4()}")
            session = session / ("d" * (size - len(scratch) - 1))
            session.mkdir(mode=0o700)
        stage = str(session)
        (session / "shm").mkdir()
        stage_bridge(session)
        # Cover an absent device, a failed driver copy and a manifest that
        # the Vulkan loader cannot use. No vendor GPU is present on this VM.
        choice = {"cutefish": "none", "lxqt": "none", "plasma": "xclipse", "xfce": "adreno"}[environment]
        expected = "software-no-node" if choice == "none" else "software-driver"
        if environment == "xfce":
            (session / "guest-vk.json").write_text("{}")
            (session / "guest-vk.so").write_bytes(b"invalid")
        if native:
            # No render node on GitHub hosted runners. As in chroot,
            # explicitly select the isolated control rather than simulating
            # a hardware session that was allowed to fall back silently.
            expected = "software-disabled"
        gpu = "off" if native else "auto"
        (session / "desktop.sh").write_text(f"gpu={gpu}\nvk_choice={choice}\n" + desktop)
        user = ["-i", "1000:1000"]
        if name == "debian-cutefish-native":
            user.extend(["-b", f"{PHONE}:/mnt/Android!"])
        desktop_proot = proot
        if darling:
            desktop_proot = ["proot-darwin/src/proot", *proot[1:]]
            uid = os.getuid()
            accounts = [line for line in original.splitlines() if not line.startswith(b"luminux:")]
            accounts.append(f"luminux:x:{uid}:{uid}:Luminux:/home/luminux:/bin/sh".encode())
            (session / "passwd").write_bytes(b"\n".join(accounts) + b"\n")
            (session / "passwd").chmod(0o400)
            user = ["-i", f"{uid}:{uid}", "-b", stage + "/passwd:/etc/passwd"]
        command = [*desktop_proot, *user, "-b", stage + ":/tmp", "-b", stage + "/shm:/dev/shm",
                   *shell, "/tmp/desktop.sh"]
        menu_error = None
        try:
            check_desktop(command, panel, session, name + "-proot", expected, wayland)
        except subprocess.CalledProcessError as error:
            if not menus:
                raise
            print("PRoot interactions failed. Also testing chroot.", flush=True)
            menu_error = error
        if native and not browser and not windows and not menus:
            data = home / ".local/share"
            assert (data / "luminux-store/featherpad/app").is_file()
            assert (data / "applications/luminux-store-featherpad.desktop").is_file()
            # Start both launch tests with the same catalog and same theme.
            subprocess.run([*proot, "-i", "1000:1000", "-b", stage + ":/tmp", *shell, "-ec",
                            "/opt/luminux-cutefish/current/usr/bin/luminux-store --remove featherpad"],
                           check=True, timeout=30)
            # Start the chroot clone and the cache test with the same absent
            # calculator. Only remove the package installed by this fixture.
            subprocess.run([*proot, "-0", "-b", stage + ":/tmp", *shell, "-ec",
                            "dpkg --remove galculator"], check=True, timeout=60)

    # Keep the PRoot installation intact. Only the disposable clone and
    # private session directory receive Android ownership for native launch.
    base = Path("/data/user/0/app.luminux.android")
    owner = f"{os.getuid()}:{os.getgid()}"
    subprocess.run(["sudo", "mkdir", "-p", base.parent], check=True)
    subprocess.run(["sudo", "mkdir", base], check=True)
    subprocess.run(["sudo", "chown", owner, base], check=True)
    root = base / "no_backup/systems" / f"linux-{uuid.uuid4()}" / "rootfs"
    root.parent.mkdir(parents=True)
    token = str(uuid.uuid4())
    session = base / "files" / f"display-{token}"
    session.mkdir(parents=True, mode=0o700)
    helper = Path(os.environ["RUNNER_TEMP"]) / "chroot-helper"
    try:
        if independent_install:
            shutil.move(clean, root)
        else:
            subprocess.run(["cp", "-a", "--reflink=auto", guest, root], check=True)
        if native and not browser and not windows and not menus:
            # Remove just the fixture from the disposable chroot copy. Each
            # runtime must independently import the DMG through Files.
            shutil.rmtree(root / "home/luminux/Applications/CotEditor.app")
        stage_bridge(session)
        (session / "desktop.sh").write_text(desktop)
        accounts = [line for line in original.splitlines() if not line.startswith(b"luminux:")]
        accounts.append(b"luminux:x:11001:11001:Luminux:/home/luminux:/bin/sh")
        (session / "passwd").write_bytes(b"\n".join(accounts) + b"\n")
        with (session / "lease").open("wb") as lease:
            fcntl.lockf(lease, fcntl.LOCK_EX, 1)
            if name in ("debian-cutefish-native", "debian-lxqt", "ubuntu-lxqt"):
                # Only the disposable clone has the app UID. Never run APT as host root.
                apt_stage = prepare_native_apt(base, root, helper, b"\n".join(accounts) + b"\n", native)
            else:
                subprocess.run(["sudo", "chown", "-hR", "11001:11001", base], check=True)
            command = ["sudo", helper, "desktop-browser" if environment == "cutefish" else "desktop", root, token]
            if name == "debian-cutefish-native":
                subprocess.run(["sudo", "chown", "-h", "11001:11001", PHONE, PHONE / "Phone note.txt"], check=True)
                command.append("android-files")
            check_desktop(command, panel, session, name + "-chroot", "software-disabled", wayland, lease)
    finally:
        if name == "debian-cutefish-native":
            subprocess.run(["sudo", "chown", "-h", owner, PHONE, PHONE / "Phone note.txt"], check=True)
        subprocess.run(["sudo", "chown", "-hR", owner, base], check=True)
        if wayland:
            save_frames(session, name + "-chroot")
    if menus and menu_error:
        raise menu_error
    if name == "debian-cutefish-native":
        for tree in (guest, root):
            target = tree / "mnt/Android"
            assert not os.path.ismount(target) and not any(target.iterdir())
        check_native_apply(proot, shell, root, apt_stage)
    if browser:
        assert (session / "graphics").read_text().splitlines()[5] == ("shared" if shared else "private")
        assert (session / "ns-state").read_text().strip() == ("unavailable" if shared else "ready")
    for folder in ("tmp", "proc", "dev"):
        assert not os.path.ismount(root / folder)
    for tree in (guest, root):
        assert (tree / "etc/passwd").read_bytes() == original
        assert (tree / marker.relative_to(guest)).read_text() == name
    if native:
        if independent_install:
            assert not (root / "home/luminux/saved-proot").exists()
        for tree in ((guest,) if independent_install else (guest, root)):
            assert (tree / "home/luminux/saved-proot").read_text().strip() == "cutefish-0"
        assert (root / "home/luminux/saved-chroot").read_text().strip() == "cutefish-0"
        assert not (home / "saved-chroot").exists()
    if windows:
        for tree in (guest, root):
            assert (tree / "home/luminux/.local/share/luminux-windows/prefix/user.reg").is_file()
    if native and not browser and not windows and not menus:
        assert (root / "home/luminux/.local/share/luminux-store/featherpad/app").is_file()
        assert not (home / ".local/share/luminux-store/featherpad").exists()
        check_repository(proot, shell)
    shutil.rmtree(root.parent)
    shutil.rmtree(session)
    print(f"Verified {name} session cleanup, account isolation and saved files", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "--capture":
        capture(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
    elif sys.argv[1:] == ["debian", "cutefish-native"]:
        with phone_storage():
            check_profile(*sys.argv[1:])
    else:
        check_profile(*sys.argv[1:])
