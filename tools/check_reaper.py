# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the REAPER Store install, theme, menus and stereo output in Cutefish."""
from collections import Counter
import colorsys
import io
import json
import math
import socket
import struct
import subprocess
import time
import wave

from PIL import ImageChops, ImageOps


# Run in the disposable desktop user's session. Install and initial launch
# come solely from Store clicks. Hand a project to the running DAW using
# REAPER's supported -nonewinst option, through the same Store launcher.
GUEST = r"""
import json, os, subprocess, time
from pathlib import Path

assert os.geteuid() and os.getenv("WAYLAND_DISPLAY") == "cutefish-0"
tmp = Path("/tmp")
data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
cli = ["/usr/bin/python3", "-I", "/tmp/reaper_store.py"]
assert not json.loads(subprocess.check_output([*cli, "status"], timeout=10)).get("installed_version")
profile = Path(os.environ["XDG_CONFIG_HOME"]) / "REAPER"
assert not profile.exists(), "Expected a fresh REAPER installation"
with (tmp / "store.log").open("wb") as log:
    store = subprocess.Popen(["/tmp/luminux-store", "--search", "reaper"],
                             env=dict(os.environ, LUMINUX_MENU_TRACE="1"), stdout=log, stderr=log)
    while store.poll() is None:
        if (tmp / "query-reaper").exists():
            (tmp / "query-reaper").unlink()
            reply = subprocess.check_output(["dbus-send", "--session", "--print-reply=literal",
                "--reply-timeout=3000", "--dest=org.cutefish.WindowDebug1", "/org/cutefish/WindowDebug1",
                "org.cutefish.WindowDebug1.ListWindows"], timeout=5)
            shown = [{k: w.get(k) for k in ("id", "appId", "title", "active", "state",
                                              "contentBounds", "captionButtons")}
                     for w in json.loads(reply) if w["visible"]]
            (tmp / "reaper.writing").write_text(json.dumps(shown))
            (tmp / "reaper.writing").replace(tmp / "reaper.windows")
        if (tmp / "query-theme").exists():
            (tmp / "query-theme").unlink()
            theme = profile / "ColorThemes/ReaPertinoDark13.ReaperThemeZip"
            lines = (profile / "reaper.ini").read_text(errors="replace").splitlines()
            selected = [line.partition("=")[2] for line in lines if line.lower().startswith("lastthemefn5=")]
            print("REAPER theme selection", [Path(s).name for s in selected], flush=True)
            assert selected == [str(theme)] and theme.is_file(), "Missing first-run ReaPertino selection"
            assert "transport_dock_pos=3" in lines, "Transport is not docked at the top"
            for part in ("Scripts/__startup.lua", "libSwell-user.colortheme", "reaper-menu.ini",
                         "Data/track_icons/ReaPertino/kick.png"):
                assert (profile / part).stat().st_size, part
            (tmp / "reaper.theme").touch()
        if not (tmp / "reaper.installed").exists() and (data / "luminux-store/reaper/checked").is_file():
            status = json.loads(subprocess.check_output([*cli, "status"], timeout=10))
            if status.get("installed_version"):
                print("REAPER install", status, flush=True)
                # Add the menu fixture only after the Store has created the
                # complete first-run profile in an empty configuration directory.
                templates = profile / "ProjectTemplates"
                templates.mkdir(exist_ok=True)
                (templates / "Stereo fixture.RPP").write_bytes((tmp / "LuminuxStereo.rpp").read_bytes())
                (tmp / "installed.writing").write_text(json.dumps(status))
                (tmp / "installed.writing").replace(tmp / "reaper.installed")
        for project in ("LuminuxStereo", "LuminuxSoundcheck"):
            request = tmp / ("load-" + project)
            if request.exists():
                request.unlink()
                subprocess.Popen([*cli, "open", "-nonewinst", str(tmp / (project + ".rpp"))])
        time.sleep(.12)
"""


def create_project(tmp):
    # Distinct, integral cycles per 100 ms. Channels can be measured
    # independently even when the capture starts at an arbitrary phase.
    with wave.open(str(tmp / "LuminuxStereo.wav"), "wb") as wav:
        wav.setparams((2, 2, 48000, 0, "NONE", "NONE"))
        block = b"".join(struct.pack("<hh", *(round(8000 * math.sin(math.tau * hz * i / 48000))
                                            for hz in (640, 1030))) for i in range(4800))
        wav.writeframes(block * 200)
    (tmp / "LuminuxStereo.rpp").write_text("""<REAPER_PROJECT 0.1 "7.0/linux-arm64" 0
  SAMPLERATE 48000 1 0
  <TRACK
    NAME "L 640 Hz + R 1030 Hz"
    <ITEM
      POSITION 0
      LENGTH 20
      NAME "LuminuxStereo.wav"
      <SOURCE WAVE
        FILE "LuminuxStereo.wav"
      >
    >
  >
>
""")


def create_soundcheck(tmp):
    # Exercise the parts of ReaPertino that require an actual session:
    # icons inferred from channel names, selected regions and mixer strips.
    # Only non-musical test tones are used. No media or plug-ins downloaded.
    tracks = (
        ("Kick", 0xe99520, "01101"), ("Snare", 0xe3ae25, "01101"),
        ("Hi-Hat", 0xd9bf27, "11101"), ("Shaker", 0xbcc92d, "00111"),
        ("Sub Bass", 0x83c432, "01101"), ("Piano", 0x35be55, "11110"),
        ("Pad", 0x20b89f, "10111"), ("Synth", 0x23a8ca, "01101"),
        ("Strings", 0x437fe8, "10111"), ("Guitar", 0x9561e3, "01101"),
        ("Lead Vocal", 0xd44993, "11111"), ("Choir", 0xef586c, "00101"),
        ("Room Mic", 0xcf774b, "11111"), ("Delay", 0x688cbe, "01111"),
        ("Reference", 0x888d96, "10010"),
    )
    sections = ((0, 16, "Intro"), (16, 16, "Verse"), (32, 16, "Chorus"),
                (48, 8, "Break"), (56, 16, "Finale"))
    lines = ['<REAPER_PROJECT 0.1 "7.0/linux-arm64" 0', '  SAMPLERATE 48000 1 0',
             '  TEMPO 120 4 4', '  CURSOR 36', '  ZOOM 17.5 0 0']
    for index, (start, _, section) in enumerate(sections, 1):
        lines.append(f'  MARKER {index} {start} "{section}" 0 0 1 R')
    for index, (name, rgb, enabled) in enumerate(tracks):
        # Different amplitude envelopes give the peak cache visible detail.
        # Each input is attenuated by at least 26 dB before the mix bus.
        file = f"probe-{index}.wav"
        with wave.open(str(tmp / file), "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", "NONE"))
            period = 12 + index * 3
            tone = [math.sin(math.tau * (11 + index) * i / 2400) for i in range(2400)]
            for tick in range(320):
                gain = 27000 * (1 - tick % period / period) ** (1 + index % 3)
                wav.writeframesraw(struct.pack("<2400h", *(int(gain * value) for value in tone)))
        # RPP stores custom colors as 0x1BBGGRR on disk.
        color = 0x1000000 | int.from_bytes(rgb.to_bytes(3, "big"), "little")
        selected = name == "Guitar"
        lines.extend(['  <TRACK', f'    NAME "{name}"', f'    PEAKCOL {color}',
                      f'    VOLPAN {0.05 - index % 5 * 0.006:.3f} {(index % 3 - 1) * .3} -1 -1 1',
                      '    TRACKHEIGHT 40 0 0', f'    SEL {int(selected)}'])
        for flag, (start, length, section) in zip(enabled, sections):
            if flag == "1":
                lines.extend(['    <ITEM', f'      POSITION {start}', f'      LENGTH {length}',
                              f'      SEL {int(selected and start == 32)}', f'      NAME "{name} · {section}"',
                              '      <SOURCE WAVE', f'        FILE "{file}"', '      >', '    >'])
        lines.append('  >')
    (tmp / "LuminuxSoundcheck.rpp").write_text("\n".join([*lines, ">", ""]))


def measure(pcm, playing):
    """Require consecutive matching windows or real silence, never a socket timeout."""
    def amplitude(data, hz):
        step = math.tau * hz / 48000
        return 2 * math.hypot(*(sum(sample * basis(i * step) for i, sample in enumerate(data))
                                for basis in (math.sin, math.cos))) / len(data)

    block = bytearray()
    end = time.monotonic() + 10
    matches = peak = 0
    while time.monotonic() < end:
        chunk = pcm.recv(4800 * 4 - len(block))
        assert chunk, "PCM disconnected"
        block.extend(chunk)
        if len(block) < 4800 * 4:
            continue
        samples = struct.unpack("<9600h", block)
        block.clear()
        peak = max(map(abs, samples))
        if playing:
            left, right = samples[::2], samples[1::2]
            l, r = amplitude(left, 640), amplitude(right, 1030)
            good = (min(l, r) > 1000 and amplitude(left, 1030) < l / 10
                    and amplitude(right, 640) < r / 10)
        else:
            good = peak < 20
        matches = matches + 1 if good else 0
        if matches == 5:
            if playing:
                print("REAPER 48 kHz PCM amplitudes L640/R1030", round(l), round(r), flush=True)
            return
    raise AssertionError(("Unexpected REAPER PCM", playing, peak))


def evaluation_button(image, window):
    # Only act on the explicit trial button, after its countdown. Never
    # accept license terms or dismiss an unrecognized dialog with Enter.
    x, y, width, height = window["contentBounds"]
    right, bottom = x + width, y + height
    # SWELL places this control at the lower right of About REAPER.
    region = image.crop((right - 145, bottom - 35, right - 23, bottom - 16)).convert("L")
    # The full Linux install also themes SWELL dialogs. Normalize the
    # button's background before OCR without relaxing the trial label check.
    if region.getpixel((1, 1)) < 128:
        region = ImageOps.invert(region)
    region = ImageOps.expand(ImageOps.autocontrast(region), 5, 255)
    for scale in (3, 5):
        buffer = io.BytesIO()
        region.resize((region.width * scale, region.height * scale)).save(buffer, format="PNG")
        text = subprocess.check_output(["tesseract", "stdin", "stdout", "--psm", "7"],
                                       input=buffer.getvalue(), timeout=8).decode().strip()
        if text.casefold() == "still evaluating":
            return right - 84, bottom - 26
    print("Trial button not ready", repr(text), flush=True)


def check_dark13(image, bounds):
    # Dark 13's col_arrangebg is #141414 (theme/palettes/dark13.toml).
    # Sample the empty timeline away from the track list, transport and
    # ruler. Permit grid lines, the edit cursor and rounding on readback.
    x, y, width, height = bounds
    grid = image.crop((x + width // 2, y + height // 5,
                       x + width * 9 // 10, y + height // 3)).convert("RGB")
    colors = Counter(grid.getdata())
    matching = sum(n for rgb, n in colors.items() if all(18 <= c <= 22 for c in rgb))
    print("ReaPertino Dark 13 timeline", colors.most_common(3), flush=True)
    assert matching > grid.width * grid.height // 2, "REAPER did not render the Dark 13 timeline"


def check_soundcheck(image, bounds):
    """Check what the running editor drew, independently of the installed files."""
    assert image.size == (1920, 1080)
    x, y, width, height = bounds
    editor = image.crop((x, y, x + width, y + height)).convert("RGB")

    def hues(box, minimum):
        # Allow anti-aliasing and different brightness on each surface.
        counts = Counter()
        for rgb, pixels in Counter(editor.crop(box).getdata()).items():
            if max(rgb) - min(rgb) >= 50:
                hue = colorsys.rgb_to_hsv(*rgb)[0]
                counts[round(hue * 12) % 12] += pixels
        return sorted(key for key, count in counts.items() if count >= minimum)

    # Inspector occupies the first 235 px. The icon column sits 45 px
    # inside the track list, clear of the vertical track-color stripe.
    icons = hues((255, 152, 310, height - 310), 30)
    clips = hues((width * 2 // 5, 152, width - 30, height - 310), 2000)
    mixer = hues((250, height - 90, width - 125, height), 350)
    print("ReaPertino rendered hues (icons, clips, mixer)", icons, clips, mixer, flush=True)
    assert len(icons) >= 5, "Missing inspector or colored track icons"
    assert len(clips) >= 5, "Missing colored arrangement"
    assert len(mixer) >= 7, "Missing colored mixer strips"
    # Dark 13's green Play control must light up in the upper transport.
    controls = editor.crop((width // 4, 0, width // 2, 65))
    assert sum(g > r + 65 and g > b + 45 for r, g, b in controls.getdata()) > 150, (
        "Missing active Play button at the top of the workspace")


def check_reaper(tmp, runtime, point, click, frame, type_command, stream):
    (tmp / "luminux-store.status").write_text("1 none idle off\n")
    (tmp / "reaper-check.py").write_text(GUEST)
    (tmp / "reaper-check").write_text(
        "python3 -u /tmp/reaper-check.py >/tmp/reaper.log 2>&1\ntouch /tmp/reaper.done\n")
    create_project(tmp)
    create_soundcheck(tmp)

    def wait_for(predicate, seconds, message):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (tmp / "reaper.done").exists():
            value = predicate()
            if value:
                return value
            time.sleep(.35)
        raise AssertionError((runtime, message))

    def capture(name, x=64, y=310):
        time.sleep(.6)
        for i in range(4):
            point(x + i, y)
            image = frame()
        image.save(tmp / ("wayland-reaper-" + name + ".png"))
        return image

    def button(name):
        window = active()
        if window.get("title") != "App Store":
            return
        left, top, width, _ = window["contentBounds"]
        x, y = left + width - 77, top + 93
        image = capture(name, x, y)
        chip = image.crop((x - 31, y - 14, x + 38, y + 15)).convert("RGB")
        if sum(b > r + 110 and b > g + 60 for r, g, b in chip.getdata()) > 700:
            return x, y

    def key(symbol):
        for pressed in (1, 0):
            stream.sendall(struct.pack(">BBHI", 4, pressed, 0, symbol))
            time.sleep(.14)

    def status():
        path = tmp / "reaper-menu.status"
        return path.read_text().strip() if path.exists() else ""

    previous = None

    def active():
        nonlocal previous
        (tmp / "query-reaper").touch()
        path = tmp / "reaper.windows"
        wait_for(path.is_file, 7, "WindowDebug did not answer")
        windows = json.loads(path.read_bytes())
        path.unlink()
        if windows != previous:
            print("Visible windows", runtime, windows, flush=True)
            previous = windows
        return next((w for w in windows if w["active"]), {})

    attempts = 0
    def editor():
        nonlocal attempts
        window = active()
        assert all(w["title"] != "Error opening devices" for w in previous), "REAPER audio device error"
        about = next((w for w in previous if w["title"].startswith("About REAPER v")), None)
        if about:
            button_position = evaluation_button(capture("03-first-run"), about)
            if button_position:
                # The non-modal About window can paint above the main
                # window without owning keyboard focus. Click its actual
                # button after pointer entry and motion on the X surface.
                attempts += 1
                assert attempts <= 4, "Still Evaluating button did not respond"
                x, y = button_position
                print("Still Evaluating button", x, y, attempts, flush=True)
                point(x - 8, y)
                point(x, y)
                time.sleep(.55)
                point(x, y, 1)
                time.sleep(.35)
                point(x, y)
                time.sleep(.55)
        elif ("REAPER" in window.get("title", "") and window["contentBounds"][2] >= 620
              and window["contentBounds"][3] >= 360):
            return window["id"]

    try:
        type_command("sh /tmp/reaper-check")
        click(*wait_for(lambda: button("01-install"), 45, "Missing Store install button"))
        wait_for((tmp / "reaper.installed").is_file, 180, "No REAPER installation")
        receipt = json.loads((tmp / "reaper.installed").read_bytes())
        assert receipt["installed_version"] == receipt["latest_version"] and receipt["auto_update"], receipt
        click(*wait_for(lambda: button("02-open"), 30, "Missing Store Open button"))
        time.sleep(8)
        original = wait_for(editor, 55, "No active REAPER editor")
        print("REAPER main window", original, status(), flush=True)
        window = active()
        assert window["id"] == original
        if window["state"] != "maximized":
            _, _, expand = window["captionButtons"]
            x, y, width, height = expand
            click(x + width // 2, y + height // 2)
            wait_for(lambda: active().get("state") == "maximized", 10, "REAPER did not maximize")
        deadline = time.monotonic() + 12
        while status() != "hidden" and time.monotonic() < deadline:
            time.sleep(.3)
        integrated = capture("04-editor")
        (tmp / "query-theme").touch()
        wait_for((tmp / "reaper.theme").is_file, 8, "ReaPertino was not selected on first launch")
        window = active()
        assert window.get("id") == original, "REAPER lost focus before the theme check"
        check_dark13(integrated, window["contentBounds"])
        print("Verified ReaPertino Dark 13 on first launch", runtime, flush=True)

        hidden = status() == "hidden"
        if hidden:
            # Locate File after the active app name, as in the ArtCraft checks.
            groups = []
            for x in range(44, 755):
                if any(min(integrated.getpixel((x, y))[:3]) > 180 for y in range(8, 25)):
                    if not groups or x - groups[-1][-1] > 10:
                        groups.append([])
                    groups[-1].append(x)
            assert len(groups) >= 5, "No global REAPER menu"
            x = (groups[1][0] + groups[1][-1]) // 2
            click(x, 16)
            popup = capture("05-file", x + 40, 51)
            diff = ImageChops.difference(integrated, popup).crop((x, 32, x + 220, 365))
            assert sum(diff.convert("L").histogram()[20:]) > 1100, "No visible File menu"
            rows = tmp / "reaper-menu.rows"
            wait_for(rows.is_file, 8, "No File menu data")
            # Cutefish uses 26 px rows and 12 px separators. Only click a
            # known, non-destructive action that opens a verifiable dialog.
            y = 51
            templates_y = None
            for label in rows.read_text().splitlines():
                if label.lower().startswith("project templates"):
                    templates_y = y
                if label.lower().startswith("project settings"):
                    break
                y += 26 if label else 12
            else:
                raise AssertionError(("Missing Project settings", rows.read_text()))
            assert y < 700 and templates_y
            point(x + 70, templates_y)
            time.sleep(.7)
            nested = capture("05-templates", x + 72, templates_y)
            delta = ImageChops.difference(popup, nested).crop((x + 370, 55, x + 780, 660))
            assert sum(delta.convert("L").histogram()[20:]) > 750, "No project templates submenu"
            point(x + 40, y)
            time.sleep(.45)
            click(x + 40, y)
            wait_for(lambda: "project settings" in active().get("title", "").lower(), 15,
                     "File action did not open Project Settings")
            capture("06-project-settings")
            assert (tmp / "reaper-menu.activated").read_text().strip() == label
            key(0xff1b)
            wait_for(lambda: active().get("id") == original, 12, "Editor did not regain focus")
        else:
            print("Global menu unavailable", status(), flush=True)
        (tmp / "load-LuminuxStereo").touch()
        wait_for(lambda: "LuminuxStereo" in active().get("title", ""), 30, "Project not opened")
        assert active()["id"] == original, "A second REAPER window was launched"
        capture("07-stereo")
        with socket.socket(socket.AF_UNIX) as pcm:
            pcm.settimeout(5)
            pcm.connect(str(tmp / "audio.pcm"))
            measure(pcm, False)
            key(ord(" "))
            measure(pcm, True)
            capture("08-playing")
            key(ord(" "))
            measure(pcm, False)
        capture("09-stopped")
        assert hidden, "REAPER in-window menu was not replaced"
        print("Verified REAPER Store install, Open, File action, stereo playback and stop", runtime, flush=True)

        (tmp / "load-LuminuxSoundcheck").touch()
        wait_for(lambda: "LuminuxSoundcheck" in active().get("title", ""), 30, "Soundcheck not opened")
        capture("10-multitrack", 930, 48)
        window = active()
        assert window["id"] == original and window["state"] == "maximized", window
        key(ord(" "))
        playing = capture("11-multitrack-playing", 930, 48)
        key(ord(" "))
        check_soundcheck(playing, window["contentBounds"])
        print("Verified ReaPertino workspace in a 15-track project", runtime, flush=True)
    except Exception:
        capture("failure")
        raise
    finally:
        for name in ("reaper.log", "reaper-menu.status", "reaper-menu.rows", "store.log"):
            log = tmp / name
            if log.is_file():
                print(name, log.read_bytes()[-3900:].decode(errors="replace"), flush=True)
