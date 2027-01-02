#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Adapt the unmodified Cockos executable within this desktop session only."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def display(runtime):
    # Read only the compositor's authenticated display. Reject inherited
    # credentials from the parent labwc display or a different session.
    info = json.loads((runtime / "reaper-x11.json").read_bytes())
    auth = Path(info["XAUTHORITY"])
    if (not re.fullmatch(r":[0-9]+", info["DISPLAY"]) or auth.name != "Xauthority"
            or not auth.resolve(strict=True).is_relative_to(runtime.resolve())
            or auth.stat().st_mode & 0o077):
        raise ValueError("invalid private XWayland display")
    return dict(DISPLAY=info["DISPLAY"], XAUTHORITY=str(auth), GDK_BACKEND="x11")


def extension(profile, data):
    # Keep the library outside the versioned publisher tree. Never let a
    # persistent extension symlink point into a future session's /tmp.
    plugins = profile / "UserPlugins"
    plugins.mkdir(mode=0o700, exist_ok=True)
    target = data / "luminux-store/reaper/reaper_luminux.so"
    link = plugins / target.name
    if os.path.lexists(link) and (not link.is_symlink() or link.readlink() != target):
        raise ValueError("a different REAPER extension already uses this name")
    payload = (Path("/tmp") / target.name).read_bytes()
    if not target.is_file() or target.is_symlink() or target.read_bytes() != payload:
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            tmp = Path(folder) / target.name
            tmp.write_bytes(payload)
            tmp.chmod(0o500)
            tmp.replace(target)
    if not link.is_symlink():
        link.symlink_to(target)


def launch(argv):
    home = Path.home()
    profile = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "REAPER"
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    theme = os.environ.pop("LUMINUX_REAPER_THEME", "")
    # First run only. Android supplies a PulseAudio monitor at 48 kHz.
    # REAPER defaults to JACK, which the guest does not run.
    try:
        with (profile / "reaper.ini").open("x") as ini:
            ini.write("[reaper]\nlinux_audio_mode=3\nlinux_audio_nch_in=0\n"
                      "linux_audio_nch_out=2\nlinux_audio_srate=48000\nlinux_audio_bsize=512\n"
                      "linux_audio_bufs=4\nlinux_audio_bits=32\nlinux_audio_srateor=1\n")
            if theme:
                ini.write(f"lastthemefn5={theme}\n")
    except FileExistsError:
        pass
    # Avoid the default 200 ms PulseAudio queue in front of the desktop
    # monitor and AudioTrack. Keep explicit user latency overrides.
    os.environ.setdefault("PULSE_LATENCY_MSEC", "60")
    os.environ.pop("LUMINUX_REAPER_MENU", None)
    if os.environ.get("WAYLAND_DISPLAY") == "cutefish-0":
        os.environ.update(display(Path(os.environ["XDG_RUNTIME_DIR"])))
        try:
            if subprocess.run(["/usr/bin/python3", "-I", "/tmp/menu_integration.py",
                               "allowed", "reaper.desktop"], timeout=3).returncode == 0:
                extension(profile, Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share"))
                os.environ["LUMINUX_REAPER_MENU"] = "1"
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            print("REAPER keeping local menus:", error, file=sys.stderr)
    os.execv(argv[0], argv)


if __name__ == "__main__":
    try:
        launch(sys.argv[1:])
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"REAPER launch failed: {error}")
