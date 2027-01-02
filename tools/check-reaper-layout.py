#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the pinned upstream installer and its real undo in a disposable profile."""
import os
from pathlib import Path
import runpy
import tempfile


def verify():
    assert os.geteuid() != 0
    with tempfile.TemporaryDirectory(prefix="REAPER workspace ") as home:
        os.environ.update(HOME=home, XDG_CONFIG_HOME=f"{home}/.config", XDG_DATA_HOME=f"{home}/data")
        store = runpy.run_path(str(Path(__file__).resolve().parents[1] / "app/src/main/assets/reaper_store.py"))
        profile = store["PROFILE"]
        ini = profile / "reaper.ini"
        startup = profile / "Scripts/__startup.lua"
        store["directory"](store["ROOT"])
        store["new_profile"]()

        def check_workspace():
            assert store["has_layout"]()
            assert f'lastthemefn5={store["THEME"]}' in ini.read_text().splitlines()
            assert "transport_dock_pos=3" in ini.read_text().splitlines()
            assert (profile / "Data/track_icons/ReaPertino/kick.png").is_file()
            assert "ReaPertino" in startup.read_text()
            assert "[Main toolbar]" in (profile / "reaper-menu.ini").read_text()

        check_workspace()
        store["change_layout"](True)
        assert not store["has_layout"]() and not store["THEME"].exists()
        assert "lastthemefn5" not in ini.read_text()
        assert "linux_audio_mode=3" in ini.read_text()
        print("Verified clean ReaPertino setup and rollback from a relocated profile")

        original = ("[reaper]\nlastthemefn5=/my/previous.ReaperThemeZip\ntransport_dock_pos=2\n"
                    "linux_audio_mode=1\nlinux_audio_srate=44100\n")
        ini.write_text(original)
        startup.parent.mkdir(exist_ok=True)
        startup.write_text("-- user startup\n")
        store["change_layout"](False)
        check_workspace()
        for wanted in ("linux_audio_mode=1", "linux_audio_srate=44100"):
            assert wanted in ini.read_text().splitlines()
        assert "-- user startup" in startup.read_text()
        store["change_layout"](True)
        assert all(line in ini.read_text().splitlines() for line in original.splitlines())
        assert startup.read_text() == "-- user startup\n"
        print("Verified existing user layout apply and restore, custom startup and audio settings")


if __name__ == "__main__":
    verify()
