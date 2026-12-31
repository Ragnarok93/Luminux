"""Exercise the installed Files daemon and shell in a disposable Cutefish Home."""
import configparser
import shutil
import struct
import time

from PIL import ImageChops


def check(tmp, home, runtime, type_command, point, frame, s):
    entry = home / ".local/share/applications/000-luminux-json.desktop"
    config = home / ".config/mimeapps.list"
    previous = config.read_bytes() if config.exists() else None
    assert not entry.exists()
    folder = tmp / "defaults"
    folder.mkdir()
    for name in ("Sample one.json", "Another file.json"):
        (folder / name).write_text('{"fixture":true}\n')
    recorder = folder / "record"
    recorder.write_text('#!/bin/sh\nprintf \'%s\\0\' "$@" >> /tmp/defaults/argv\n')
    recorder.chmod(0o700)
    argv = folder / "argv"
    # Keep one terminal command running throughout. Dismissing the chooser
    # may transfer focus before the next file request.
    (folder / "run").write_text("""set -eu
cd /tmp/defaults
touch ready
for step in once always reuse; do
    until test -e "$step"; do sleep .1; done
    if test "$step" = reuse; then
        xdg-open "$PWD/Another file.json"
    else
        cutefish-filemanager "$PWD/Sample one.json"
    fi
done
touch finished
""")

    def saved():
        prefs = configparser.ConfigParser(interpolation=None, strict=False)
        prefs.read(config)
        return prefs.get("Default Applications", "application/json", fallback="").split(";")[0]

    def screenshot():
        # Drain both outstanding slots before checking a fresh surface.
        for x in (82, 83, 84):
            point(x, 285)
            image = frame()
        return image

    def wait(label, ready):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            if ready():
                return
            time.sleep(.15)
        screenshot().save(tmp / f"wayland-defaults-{label}-failed.png")
        raise AssertionError(("Default Apps", runtime, label))

    try:
        assert not saved()
        entry.write_text("[Desktop Entry]\nType=Application\nName=000 Luminux JSON\n"
                         "Icon=text-x-generic\nExec=/tmp/defaults/record %f\nMimeType=application/json;\n")
        time.sleep(.6)
        point(640, 360)
        point(640, 360, 1)
        point(640, 360)
        type_command("sh /tmp/defaults/run")
        wait("terminal", lambda: (folder / "ready").exists())
        expected = b""
        for step in ("once", "always", "reuse"):
            before = screenshot()
            (folder / step).touch()
            if step != "reuse":
                def opened():
                    diff = ImageChops.difference(before, screenshot()).crop((360, 175, 920, 545))
                    return sum(diff.convert("L").histogram()[22:]) > 5000

                wait(step + "-chooser", opened)
                time.sleep(.5)
                screenshot().save(tmp / f"wayland-defaults-{step}.png")
                assert (argv.read_bytes() if argv.exists() else b"") == expected
                keys = [0xff0d] if step == "once" else [0xffe3, 0xff0d]
                for pressed, seq in ((1, keys), (0, reversed(keys))):
                    for key in seq:
                        s.sendall(struct.pack(">BBHI", 4, pressed, 0, key))
                        time.sleep(.1)
            expected += b"/tmp/defaults/Another file.json\0" if step == "reuse" else b"/tmp/defaults/Sample one.json\0"
            wait(step, lambda: argv.exists() and argv.read_bytes() == expected)
            if step != "once":
                wait("preference", lambda: saved() == entry.name)
            else:
                assert not saved()
            time.sleep(.65)
        wait("shell", lambda: (folder / "finished").exists())
        print("Verified Files Open once, Always and xdg-open reuse", runtime, flush=True)
    finally:
        entry.unlink(missing_ok=True)
        if previous is None:
            config.unlink(missing_ok=True)
        else:
            config.write_bytes(previous)
        if (folder / "finished").exists():
            shutil.rmtree(folder)
        time.sleep(.8)  # Allow the Launchpad registry to remove the temporary app.
