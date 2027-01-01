#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage a trusted local build for testing in a disposable Debian guest.

This is a build tool, never shipped in the package installer. No external
downloads, no executing the supplied editor, no claims about UI acceptance.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "artcraft-pins.json").read_text())
RELEASES = runpy.run_path(str(HERE.parent / "app/src/main/assets/artcraft.py"))["RELEASES"]


def stage(name, checkout, binary, dest):
    release = RELEASES[name]
    pin = PINS[name]
    rev = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    if rev != pin["source"] or release.version != pin["version"]:
        raise ValueError("Editor revision or Store version changed")
    if not (checkout / "luminux-artcraft-wayland/Cargo.toml").is_file():
        raise ValueError("Use the prepared source tree")
    version = release.version + "-1"
    folder = dest / "opt/luminux-artcraft" / name / version
    dest.mkdir()
    folder.mkdir(parents=True)
    target = folder / name
    shutil.copyfile(binary, target)
    # Unoptimized PhotoCraft plus its embedded resources exceeds 1 GiB.
    size = target.stat().st_size
    if not 64 <= size <= 2**31:
        raise ValueError(f"Unexpected build size: {size} bytes")
    with target.open("rb") as file:
        header = file.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:] != b"\xb7\x00":
            raise ValueError("Expected a Linux ARM64 executable")
        file.seek(0)
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    target.chmod(0o755)
    # This receipt attests to the pairing and bytes, never to menu behavior.
    receipt = {"schema": 1, "package": name, "version": version, "publisher": release.sha256,
               "editor": digest, "protocol": "cutefish-main-menu-v1"}
    (folder / "verified.json").write_text(json.dumps(receipt, sort_keys=True) + "\n")
    shutil.copyfile(HERE / "artcraft-upstream-notices.txt", folder / "notices.txt")
    print(name, rev, version, digest, folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=sorted(PINS))
    parser.add_argument("checkout", type=Path)
    parser.add_argument("binary", type=Path)
    parser.add_argument("dest", type=Path, help="new directory for the private guest overlay")
    args = parser.parse_args()
    stage(args.name, args.checkout, args.binary, args.dest)
