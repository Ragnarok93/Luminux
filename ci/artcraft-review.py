#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind an ARM64 candidate to the source, publisher release and observed Store test."""
import json
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
API = runpy.run_path(str(ROOT / "app/src/main/assets/artcraft_delivery.py"))


def record(key):
    pin = json.loads((ROOT / "ci/artcraft-pins.json").read_text())[key]
    receipt = Path("row.json")
    row = json.loads(receipt.read_text())
    if (row["key"] != key or row["version"] != pin["version"] + "-1"
            or row["deb"] != API["RELEASES"][key].sha256
            or row["archive"] != API["digest"](Path("editor.gz"))
            or row["packed"] != Path("editor.gz").stat().st_size):
        raise ValueError("Tested editor changed")
    captures = {}
    phases = ["store-01-install", "store-02-confirm", "store-03-open", "store-04-details",
              "store-05-reopen", "01-original", "02-integrated", "03-file", "05-command"]
    if key == "photocraft":
        phases.append("04-open-recent")
    for mode in ("proot", "chroot"):
        for phase in phases:
            name = f"debian-cutefish-native-artcraft-store-{mode}-wayland-{key}-{phase}.png"
            frame = Path(name)
            if not frame.is_file() or frame.stat().st_size < 4096 or frame.is_symlink():
                raise ValueError("Missing Store evidence " + name)
            captures[name] = API["digest"](frame)
    row.update(source=pin["source"], framework=pin["framework"], source_sha256=API["digest"](Path("source.tar.gz")),
               revision=os.environ["GITHUB_SHA"], run=int(os.environ["GITHUB_RUN_ID"]), captures=captures)
    receipt.write_text(json.dumps(row, sort_keys=True, indent=2) + "\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(f"### {key} {row['version']} on Debian ARM64", file=summary)
        print("Both App Store tests passed. Check the screenshots and notices before promotion.", file=summary)
        print(f"\n* Publisher executable `{row['publisher']}`\n* Editor `{row['editor']}`"
              f"\n* Source `{row['source_sha256']}`\n* Review record `{API['digest'](receipt)}`", file=summary)


if __name__ == "__main__":
    record(sys.argv[1])
