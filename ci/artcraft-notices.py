#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare an unofficial Linux editor checkout and collect its release notices.

This tool runs in the ARM64 build job, never against an installed package.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "artcraft-pins.json").read_text())

# Each input is covered by the pinned source revision. Mark modified builds in
# About. Keep the upstream credits, app IDs, paths, file formats and links.
ABOUT = {
    "photocraft": ("dialogs/credits.rs", "PhotoCraft — an open-source, native image editor written in Rust."),
    "vectorcraft": ("credits.rs", "Part of ArtCraft. MIT OR Apache-2.0."),
    "anicraft": ("src/app.rs", "Open-source 2D vector animation studio, written in Rust."),
    "designcraft": ("about.rs", "Part of the ArtCraft suite of open creative tools."),
    "effectcraft": ("panels/dialogs.rs", "Part of the ArtCraft family of creative apps."),
    "filmcraft": ("panels/dialogs.rs", "Part of the ArtCraft family."),
    "lightcraft": ("dialogs.rs", "A clean-room, pure-Rust photo library and raw developer."),
    "materialcraft": ("windows.rs", "An open-source Crafting App by the ArtCraft team and community."),
    "pdfcraft": ("dialogs/about.rs", "A clean-room, open-source PDF application written in Rust. MIT OR Apache-2.0."),
    "texturecraft": ("windows.rs", "Made by the ArtCraft team and community."),
}


def substitute(path, before, after):
    text = path.read_text()
    if text.count(before) != 1:
        raise ValueError(f"Review upstream change in {path.name} before building")
    path.write_text(text.replace(before, after))


def prepare(name, checkout):
    """Remove the restricted suite marks, including the DesignCraft inline path.

    Use the *separately licensed* app icons for artwork in compiled resources.
    Drop the restricted files from the source tarball as well. Keep their terms.
    """
    ui = checkout / "crates/ui-egui/src"
    filename, blurb = ABOUT[name]
    substitute((checkout if name == "anicraft" else ui) / filename,
               blurb, "Unofficial Luminux build with Cutefish menus.")
    icon = f"assets/app-icon/hicolor/256x256/apps/ai.storyteller.{name}.png"
    if name == "effectcraft":
        substitute(ui / "header.rs", "docs/brand/artcraft-mark.png", icon)
    if name == "filmcraft":
        for variant in ("", "-white"):
            substitute(ui / "brand.rs", f"docs/brand/artcraft-logo{variant}.png", icon)
    if name == "pdfcraft":
        for filename in ("brand.rs", "dialogs/about.rs"):
            path = ui / filename
            substitute(path, "docs/brand/artcraft-mark.svg", "assets/app-icon/pdfcraft-small.svg")
            path.write_text(path.read_text().replace('"ArtCraft"', '"PdfCraft"'))
        # The About screen should no longer assert membership of the suite.
        path = ui / "dialogs/about.rs"
        substitute(path, '.part_of(AboutImage::svg("PdfCraft", LOGO).dark(LOGO_WHITE))', '')
        text = re.sub(r'(?m)^/// The ArtCraft wordmark[^\n]*\nconst LOGO[^\n]*\n', '', path.read_text())
        if "docs/brand/" in text:
            raise ValueError("Unexpected PdfCraft logo input")
        path.write_text(text)
    if name == "designcraft":
        path = ui / "about.rs"
        old, = re.findall('const MARK_PATH: &str = "([^"]+)";', path.read_text())
        substitute(path, old, "M18,5 H41 V73 H97 V95 H18 Z")
    folder = checkout / "docs/brand"
    if not (folder / "LICENSE-brand.txt").is_file():
        raise ValueError("Review changed brand terms")
    for item in folder.iterdir():
        if item.name != "LICENSE-brand.txt":
            item.unlink()
    print("Prepared unofficial editor", name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("prepare", "collect"))
    parser.add_argument("name", choices=sorted(PINS))
    parser.add_argument("checkout", type=Path)
    parser.add_argument("dest", type=Path, nargs="?")
    args = parser.parse_args()
    root = args.checkout.resolve(strict=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if revision != PINS[args.name]["source"] or not (root / "luminux-artcraft-wayland").is_dir():
        raise ValueError("Expected a pinned, patched Luminux build checkout")
    if args.operation == "prepare":
        prepare(args.name, root)
    elif args.dest is None:
        parser.error("collect requires a new notices directory")
    else:
        collect(args.name, root, args.dest)


if __name__ == "__main__":
    main()
