#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Plan changed ArtCraft builds and apply authenticated metadata in a clean job.

The matrix artifact contains only package metadata and source pins. No Python
or shell from the planning job is copied into, or executed by, a build job.
"""
import argparse
import contextlib
import json
from pathlib import Path
import runpy
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TRACK = runpy.run_path(str(HERE / "artcraft-track.py"))
BUNDLE = runpy.run_path(str(HERE / "artcraft-catalog.py"))
CLIENT = BUNDLE["API"]
RELEASES = TRACK["WORKER"]["RELEASES"]
PINS = json.loads(TRACK["PINS"].read_text())


def live_catalog():
    # A missing catalog, network error or invalid signature must never turn
    # a scheduled scan into a full suite rebuild. Bootstrap is manual.
    with CLIENT["get"](CLIENT["CATALOG_URL"]) as response:
        if response.status != 200:
            raise ValueError("Missing published ArtCraft catalog")
        catalog = CLIENT["verify"](response.read(CLIENT["MAX_CATALOG"] + 1))
    seen = set()
    for row in catalog["editors"]:
        key, version = row["key"], row["version"]
        if (key not in RELEASES or (key, version) in seen
                or not CLIENT["HASH"].fullmatch(row["deb"])
                or not version.endswith("-1") or not TRACK["STABLE"].fullmatch(version[:-2])
                or not CLIENT["match"]({"editors": [row]}, key, version, row["publisher"])):
            raise ValueError("Unexpected published ArtCraft row")
        seen.add((key, version))
    if not seen:
        raise ValueError("Empty published ArtCraft catalog")
    return catalog


def publisher_digest(key, release):
    # Use exactly the package inspection used when generating signed rows.
    original = BUNDLE["RELEASES"][key]
    try:
        BUNDLE["RELEASES"][key] = release
        with contextlib.redirect_stdout(sys.stderr):
            return BUNDLE["publisher"](key)
    finally:
        BUNDLE["RELEASES"][key] = original


def selected(keys):
    index = live_catalog()
    with tempfile.TemporaryDirectory() as folder:
        packages = TRACK["signed_packages"](Path(folder))
    plan = {}
    for key in sorted(keys):
        previous, pin = RELEASES[key], PINS[key]
        change = TRACK["candidate"](key, previous, pin, packages)
        release, commit = change or (previous, pin["source"])
        version = release.version + "-1"
        published = [row for row in index["editors"] if row["key"] == key]
        for row in published:
            if tuple(map(int, row["version"][:-2].split("."))) > tuple(map(int, release.version.split("."))):
                raise ValueError(f"Publisher rollback for {key}")
            if row["version"] == version and row["deb"] != release.sha256:
                raise ValueError(f"Replaced published package for {key}")
        if any(row["version"] == version for row in published):
            continue
        if published and CLIENT["match"](index, key, version, publisher_digest(key, release)):
            print(f"{key} {version} reuses an authenticated executable", file=sys.stderr)
            continue
        if change:
            pin = TRACK["validate_release"](key, release, commit, pin)
        plan[key] = dict(pin=pin, size=release.size, deb=release.sha256)
    return plan


def unique_fields(pairs):
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError("Duplicate keys in ArtCraft plan")
    return data


def apply(path, editor=None):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32768:
        raise ValueError("Invalid ArtCraft plan file")
    data = json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
    if not isinstance(data, dict) or not data or not data.keys() <= PINS.keys():
        raise ValueError("Invalid ArtCraft plan")
    if editor is not None:
        if editor not in data:
            raise ValueError("Editor missing from ArtCraft plan")
        data = {editor: data[editor]}
    # Resolve only this matrix entry again using trusted checkout code,
    # current publisher signatures, GitHub tag, package and source checks.
    # Canonical JSON comparison distinguishes true from 1 and int from float.
    fresh = selected(data)
    if json.dumps(data, sort_keys=True) != json.dumps(fresh, sort_keys=True):
        raise ValueError("Stale or invalid ArtCraft plan")
    catalog = TRACK["CATALOG"].read_text()
    pins = PINS.copy()
    for key, row in fresh.items():
        previous = RELEASES[key]
        pins[key] = row["pin"]
        release = previous._replace(version=pins[key]["version"], size=row["size"], sha256=row["deb"])
        catalog = TRACK["update_catalog"](catalog, previous, release)
    TRACK["PINS"].write_text(json.dumps(pins, indent=2) + "\n")
    TRACK["CATALOG"].write_text(catalog)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("track")
    use = sub.add_parser("apply")
    use.add_argument("path", type=Path)
    use.add_argument("editor", nargs="?", choices=sorted(PINS))
    args = parser.parse_args()
    if args.action == "track":
        plan = selected(PINS)
        Path("plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        print(json.dumps(list(plan)))
    else:
        apply(args.path, args.editor)


if __name__ == "__main__":
    main()
