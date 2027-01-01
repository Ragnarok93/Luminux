# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the genuine Debian Audacity package on the two disposable ARM64 desktops."""
import fcntl
import json
import os
from pathlib import Path
import struct
import time

from check_live_store import live_store_test


# Run inside the desktop account. Only report windows from this clean test
# session. A Store "Open" transition, successful gio dispatch or splash screen
# alone cannot demonstrate that the editor started.
GUEST = r"""
import json, os, shutil, subprocess, time, wave
from pathlib import Path

assert os.geteuid() and not os.getenv("DISPLAY") and os.getenv("WAYLAND_DISPLAY") == "cutefish-0"
tmp = Path("/tmp")
with (tmp / "store.log").open("wb") as log:
    store = subprocess.Popen(["/tmp/luminux-store", "--search", "audacity"],
                             stdout=log, stderr=log)
    probed = False
    while store.poll() is None:
        if (tmp / "probe-audacity").exists() and not probed:
            probed = True
            print("Resolved Audacity", shutil.which("audacity"), flush=True)
            entry, = Path("/usr/share/applications").glob("*udacity*.desktop")
            launch = next(line[5:] for line in entry.read_text().splitlines() if line.startswith("Exec="))
            print(entry.name, launch, flush=True)
            # Exercise the publisher launcher with the session PATH override
            # removed. Preserve GTK startup and display settings. Skip if a
            # later package has already removed its explicit X11 restriction.
            if "GDK_BACKEND=x11" in launch:
                subprocess.run(["gio", "launch", entry], timeout=10, check=True,
                               env=dict(os.environ, PATH="/usr/bin:/bin"), stdin=subprocess.DEVNULL)
                time.sleep(3)
            (tmp / "probe-done").touch()
        if (tmp / "open-file").exists():
            (tmp / "open-file").unlink()
            path = tmp / "LuminuxSilence.wav"
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                f.writeframes(bytes(16000))
            subprocess.run(["gio", "launch", entry, path], timeout=10, check=True)
        if (tmp / "diagnose-audacity").exists():
            # Preserve the original failure. Diagnose separately without
            # treating this direct launch as a passing Store test.
            try:
                rc = subprocess.run(["/usr/bin/audacity"], env=dict(os.environ, GDK_BACKEND="wayland"),
                                    timeout=15, stdin=subprocess.DEVNULL)
                print("Direct Wayland exit", rc.returncode, flush=True)
            except subprocess.TimeoutExpired:
                print("Direct Wayland still running at timeout", flush=True)
            (tmp / "diagnosis-done").touch()
            break
        if (tmp / "windows.query").exists():
            (tmp / "windows.query").unlink()
            reply = subprocess.check_output(["dbus-send", "--session", "--print-reply=literal",
                "--reply-timeout=3000", "--dest=org.cutefish.WindowDebug1", "/org/cutefish/WindowDebug1",
                "org.cutefish.WindowDebug1.ListWindows"], timeout=5)
            shown = [{k: w.get(k) for k in ("id", "appId", "title", "active", "bounds")}
                     for w in json.loads(reply) if w["visible"] and not w["popup"]]
            (tmp / "windows.writing").write_text(json.dumps(shown))
            (tmp / "windows.writing").replace(tmp / "windows.json")
        time.sleep(.1)
"""


def check_audacity(tmp, runtime, point, click, frame, type_command, stream, approve_package):
    root = Path(os.environ["TEST_ROOT"])
    request = tmp / "luminux-install-audacity.request"
    (tmp / "luminux-store.status").write_text("1 none idle off\n")
    (tmp / "audacity-check.py").write_text(GUEST)
    (tmp / "audacity-check").write_text(
        "python3 -u /tmp/audacity-check.py >/tmp/audacity.log 2>&1\ntouch /tmp/audacity.done\n")

    def await_file(name, seconds):
        file = tmp / name
        deadline = time.monotonic() + seconds
        while not file.exists():
            if time.monotonic() > deadline or (tmp / "audacity.done").exists():
                raise AssertionError(("Audacity test did not receive", name))
            time.sleep(.15)
        return file

    def capture(name, x=63, y=310):
        time.sleep(.6)
        for i in range(4):
            point(x + i, y)
            image = frame()
        image.save(tmp / ("wayland-audacity-" + name + ".png"))
        return image

    def button(label):
        for _ in range(20):
            image = capture(label, 1055, 163)
            chip = image.crop((1024, 149, 1093, 178)).convert("RGB")
            if sum(b > r + 110 and b > g + 60 for r, g, b in chip.getdata()) > 700:
                return
        raise AssertionError(("No Store action", runtime, label))

    def key(*keys):
        for pressed, order in ((1, keys), (0, reversed(keys))):
            for symbol in order:
                stream.sendall(struct.pack(">BBHI", 4, pressed, 0, symbol))
                time.sleep(.14)

    def projects():
        (tmp / "windows.query").touch()
        result = await_file("windows.json", 6)
        windows = json.loads(result.read_bytes())
        result.unlink()
        # Filter only the editor's real project windows. A splash, plugin
        # scan, warning, or first-run welcome UI is never a passing result.
        editors = [w for w in windows if w["title"] == "Audacity" and
                   w["bounds"][2] >= 600 and w["bounds"][3] >= 350]
        return windows, editors

    def wait_editor(count, seconds):
        deadline = time.monotonic() + seconds
        previous = None
        ready_since = None
        while time.monotonic() < deadline:
            windows, editors = projects()
            if windows != previous:
                print("Visible windows", runtime, windows, flush=True)
                previous = windows
            welcome = next((w for w in windows if w["active"] and
                            w["title"].startswith(("Welcome to Audacity", "What's New in Audacity"))), None)
            if welcome:
                capture("welcome")
                x, y, width, height = welcome["bounds"]
                click(x + width - 47, y + height - 22)  # OK in the modeless welcome window
                ready_since = None
            elif len(editors) == count and any(w["active"] for w in editors):
                # Audacity can present its first project before its welcome
                # window. Avoid sending project shortcuts during that handoff.
                ready_since = ready_since or time.monotonic()
                if time.monotonic() - ready_since > 1:
                    return {w["id"] for w in editors}
            else:
                ready_since = None
            time.sleep(.55)
        raise AssertionError(("No active Audacity project", runtime, count))

    try:
        assert not (root / "usr/bin/audacity").exists()
        type_command("sh /tmp/audacity-check")
        button("01-install")
        click(1055, 163)
        capture("02-confirm")
        approve_package(request)
        await_file(request.name, 12)
        assert not request.is_symlink() and request.read_bytes() == b""
        request.unlink()
        live_store_test(tmp, runtime, "install-audacity")
        button("03-open")
        (tmp / "probe-audacity").touch()
        await_file("probe-done", 20)
        assert not projects()[1], "The package already opened without the adapter"
        capture("original-launch")
        click(1055, 163)
        try:
            original = wait_editor(1, 55)
        except AssertionError:
            capture("open-failed")
            (tmp / "diagnose-audacity").touch()
            time.sleep(8)
            capture("direct-diagnostic")
            await_file("diagnosis-done", 15)
            raise
        capture("04-project")
        ipc = tmp / "w/audacity-ipc"
        port, = struct.unpack("=i", (ipc / "port").read_bytes())
        assert 1 <= port <= 65535
        with (ipc / "server").open("rb") as server:
            try:
                fcntl.flock(server, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("No active Audacity IPC server lock")
        key(0xffe3, ord("n"))
        assert original < wait_editor(2, 20)
        capture("05-new")
        key(0xffe3, ord("w"))
        assert original == wait_editor(1, 20)
        capture("06-return")
        print("Verified Audacity Store install, Open, New and Close", runtime, flush=True)
        # Exercise the second process with an actual file argument. The
        # initial, empty editor must import it in the original window.
        (tmp / "open-file").touch()
        end = time.monotonic() + 30
        while time.monotonic() < end:
            windows, _ = projects()
            if any(w["id"] in original and "LuminuxSilence" in w["title"] for w in windows):
                break
            time.sleep(.4)
        else:
            raise AssertionError(("Second launch failed to deliver the WAV", windows))
        capture("07-imported")
        print("Verified second Audacity launch delivered audio to the first project", runtime, flush=True)
    except Exception:
        capture("failure")
        raise
    finally:
        for name in ("audacity.log", "store.log"):
            log = tmp / name
            if log.is_file():
                print(name, log.read_bytes()[-3900:].decode(errors="replace"), flush=True)
