#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bundle the exact prepared Linux editor sources alongside its executable.

Run in the same disposable build job. This is deliberately separate from
the client installer and never consumes publisher executables or user data.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
NOTICES = runpy.run_path(str(HERE / "artcraft-notices.py"))
PINS = NOTICES["PINS"]
ROOT = HERE.parent


def replay(name, editor, notices, build_log):
    """Recover inputs from a clean pinned checkout and a cached build record."""
    if editor != ROOT / "editor" or not build_log.is_file() or build_log.is_symlink():
        raise ValueError("Replay needs a fresh editor/ checkout and its saved build JSONL file")
    with tempfile.TemporaryDirectory() as temporary:
        temp = Path(temporary)
        # Run the same pin, patch, artwork and resource steps as the builder.
        # The build script is itself in the cache key. Stop before Cargo.
        script = (HERE / "artcraft-private.sh").read_text()
        prepare = script[:script.index("features=()")]
        if 'ci/artcraft-notices.py prepare "$key" editor' not in prepare or "cargo " in prepare:
            raise ValueError("Review the changed source preparation procedure")
        subprocess.run(["bash", "-s", "--", name, temp / "unused"], input=prepare,
                       cwd=ROOT, text=True, check=True)
        (editor / "target").mkdir()
        shutil.copyfile(build_log, editor / "target/luminux-build.jsonl")
        # Cargo metadata fetches all locked source inputs without compiling.
        fresh = temp / "notices"
        NOTICES["collect"](name, editor, fresh)
        for file in ("NOTICE.txt", "inventory.json"):
            if (fresh / file).read_bytes() != (notices / file).read_bytes():
                raise ValueError(f"Cached {file} differs from the reconstructed build inputs")


def check_terms(inventory):
    # The upstream deny.toml policies for AniCraft and PdfCraft document
    # most of these identifiers. Unknown terms need review before release.
    known = {
        "MIT", "MIT-0", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "Zlib",
        "0BSD", "BSL-1.0", "Unicode-3.0", "Unicode-DFS-2016", "Unlicense", "CC0-1.0",
        "OFL-1.1", "Ubuntu-font-1.0", "CDLA-Permissive-2.0", "IJG", "MPL-2.0",
        "NCSA", "Zlib-acknowledgement", "X11", "GPL-3.0-or-later",
    }
    review = []
    for package in inventory["packages"]:
        terms = (package["license"] or "").replace("Apache-2.0 WITH LLVM-exception", "Apache-2.0")
        # Choose the Apache alternative for the exact self_cell release
        # used across all ten workspaces. Do not allow GPL-2.0-only alone.
        if (package["name"] == "self_cell" and package["version"] == "1.3.0"
                and package["checksum"] == "2ab42ca02749e120097e328d91d415325bdf43b1c72c4c8badf37375fe40a813"
                and terms == "Apache-2.0 OR GPL-2.0-only"):
            terms = "Apache-2.0"
        # VectorCraft's serial device stack uses this dual-licensed crate.
        if (package["name"] == "unescaper" and package["version"] == "0.1.10"
                and package["checksum"] == "7285e83a80ce76f5e7bce79fa41f68d78ba62d1003cf27bf748ab24413808cf4"
                and terms == "MIT OR GPL-3.0-only"):
            terms = "MIT"
        ids = {part for part in re.split(r"\s+|[/()]", terms) if part and part not in ("AND", "OR")}
        if not ids or ids - known:
            review.append(f"{package['name']} {package['version']} ({terms or package.get('license_file')})")
    if review:
        raise ValueError("Review additional dependency terms before redistribution: " + ", ".join(review))


def git_files(path):
    files = subprocess.check_output(["git", "ls-files", "-z", "--recurse-submodules"], cwd=path)
    return {Path(os.fsdecode(row)) for row in files.split(b"\0") if row}


def add(archive, name, contents, executable=False):
    """Stable metadata. Only regular files below a single extraction root."""
    path = Path(name)
    if path.is_absolute() or ".." in path.parts or ".git" in path.parts:
        raise ValueError(f"Unsafe archive entry {path}")
    info = tarfile.TarInfo(str(Path("source") / path))
    info.mode = 0o755 if executable else 0o644
    info.size = len(contents)
    archive.addfile(info, io.BytesIO(contents))


def add_file(archive, root, path, prefix=""):
    file = root / path
    if not file.resolve(strict=True).is_relative_to(root) or not file.is_file():
        raise ValueError(f"Invalid source file {file}")
    add(archive, Path(prefix) / path, file.read_bytes(), bool(file.stat().st_mode & 0o111))


def tree(archive, path, prefix, revision, editor=False):
    if path.is_symlink() or NOTICES["git_revision"](path) != revision:
        raise ValueError(f"Mismatched source for {prefix}")
    tracked = git_files(path)
    if editor:
        # Include only the source additions made by artcraft-source.py.
        bridge = Path("luminux-artcraft-wayland")
        tracked.add(bridge / "cutefish-main-menu-v1.xml")
        tracked.update(bridge / child for child in git_files(HERE / "artcraft-wayland"))
        added = [p.relative_to(path) for pattern in ("src", "apps/*/src", "crates/ui-egui/src")
                 for p in path.glob(pattern + "/cutefish_menu.rs")]
        if len(added) != 1:
            raise ValueError("Expected one menu adapter")
        tracked.update(added)
    else:
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=path, check=True)
    for relative in sorted(tracked):
        # Preserve attribution and documentation used by include_str! but
        # never ship marks, previews, unrelated installers or compiled tools.
        if relative.parts[:2] == ("docs", "brand") and relative.name != "LICENSE-brand.txt":
            continue
        if (relative.parts[0] in {".github", "target"}
                or relative.suffix.lower() in {".dmg", ".dll", ".exe", ".msi", ".dylib", ".apk"}
                or (relative.parts[0] in {"docs", "book"}
                    and relative.suffix.lower() in {".png", ".jpg", ".webp", ".gif", ".mp4", ".svg"})):
            continue
        add_file(archive, path, relative, prefix)


def dependencies(archive, name, editor, inventory):
    # The two different craft-xml revisions in AniCraft have the same
    # version. Preserve source identity instead of flattening via cargo vendor.
    used = NOTICES["packages"](name, editor)

    def key(p):
        return p["name"], p["version"], p.get("source")

    if [key(p) for p in used] != [key(p) for p in inventory["packages"]]:
        raise ValueError("Notices do not match the compiled dependency graph")
    lock = tomllib.loads((editor / "Cargo.lock").read_text())["package"]
    checksums = {key(p): p.get("checksum") for p in lock}
    done = set()
    for package, declared in zip(used, inventory["packages"], strict=True):
        root = NOTICES["package_root"](package, editor)
        source = package["source"]
        checksum = checksums[key(package)]
        if declared["checksum"] != checksum:
            raise ValueError(f"Receipt changed for {package['name']}")
        if not source or source in done:
            continue
        if source.startswith("git+"):
            repo = source.split("?")[0].rsplit("/", 1)[-1].removesuffix(".git")
            sha = source.split("#")[-1]
            tree(archive, root, f"git/{repo}/{sha}", sha)
            done.add(source)
        else:
            # Original crates.io archives contain both source and licenses.
            # Use authenticated lockfile bytes, never an unpacked cache tree.
            filename = f"{package['name']}-{package['version']}.crate"
            file = root.parents[2] / "cache" / root.parent.name / filename
            data = file.read_bytes()
            if hashlib.sha256(data).hexdigest() != checksum:
                raise ValueError(f"Crate checksum mismatch for {filename}")
            add(archive, "crates.io/" + filename, data)


def instructions(archive, name, inventory):
    # Reuse the actual build invocation, environment and feature choices.
    script = (HERE / "artcraft-private.sh").read_text()
    build = script[script.index("features=()"):script.index('binary="editor/')]
    run = ["#!/usr/bin/env bash", "set -euo pipefail", 'cd "$(dirname "$0")"',
           f"key={name}", "toolchain=1.100.0",
           "unset CRAFT_I18N_DIR CRAFT_I18N_REQUIRED CRAFT_FONTS_DIR CRAFT_FONTS_REQUIRED VECTORCRAFT_PACKAGED"]
    if "craft-fonts" in inventory:
        run.append('export CRAFT_FONTS_DIR="$PWD/craft-fonts" CRAFT_FONTS_REQUIRED=1')
    if "craft-i18n" in inventory:
        run.append('export CRAFT_I18N_DIR="$PWD/craft-i18n" CRAFT_I18N_REQUIRED=1')
    if name == "vectorcraft":
        run.append("export VECTORCRAFT_PACKAGED=1")
    add(archive, "rebuild.sh", ("\n".join(run) + "\n" + build).encode(), True)
    doc = f"""Unofficial Luminux build based on {name} {inventory['version']} by the ArtCraft team
https://github.com/storytold/{name}/tree/{inventory['source']}

editor/ is the prepared source, including local patches, the Wayland protocol
and client, and Cargo.lock. The build removes the restricted suite artwork.
The notices/ directory identifies dependency licenses, original sources and
checksums. The combined build is distributed under GPL-3.0-or-later.

On Linux ARM64 install the compiler dependencies listed in
.github/workflows/editor-store.yml and run
    rustup toolchain install 1.100.0 --profile minimal
    bash rebuild.sh
The resulting binary is editor/target/release/{name}. Do not reapply patches.
Cargo uses the original locked upstream locations and needs network access
unless the dependencies are already cached. The complete compiled dependency
sources are also included for inspection and modification. Crates.io files
are original gzip tar archives. Git sources are grouped by project and exact
revision. To work on one dependency locally, unpack it if needed and point a
Cargo [patch] entry for that upstream source at the local package directory.

ci/ includes the original preparation and packaging scripts. To reproduce
the preparation step, use a fresh checkout of the release commit above and
the pinned Cutefish protocol listed in .github/workflows/editor-store.yml. See
ci/artcraft-private.sh. The resource revisions are in notices/inventory.json.
"""
    add(archive, "README.txt", doc.encode())


def write_bundle(name, editor, notices, raw):
    pin = PINS[name]
    inventory = json.loads((notices / "inventory.json").read_text())
    check_terms(inventory)
    if (inventory["schema"] != 1 or inventory["name"] != name or inventory["source"] != pin["source"]
            or inventory["version"] != pin["version"] or inventory["target"] != "aarch64-unknown-linux-gnu"
            or not (editor / "target/luminux-build.jsonl").is_file() or not (notices / "NOTICE.txt").stat().st_size):
        raise ValueError("Expected the complete ARM64 build and matching notices")
    i18n = editor / "craft-i18n.rev"
    if (inventory.get("craft-fonts") != pin.get("fonts")
            or inventory.get("craft-i18n") != (i18n.read_text().strip() if i18n.is_file() else None)):
        raise ValueError("Missing or changed editor resources")
    lock = subprocess.check_output(["git", "show", "HEAD:Cargo.lock"], cwd=editor)
    if hashlib.sha256(lock).hexdigest() != pin["lock"]:
        raise ValueError("Unexpected upstream lockfile")
    with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=4) as gz:
        with tarfile.open(fileobj=gz, mode="w|") as archive:
            instructions(archive, name, inventory)
            for file in ("inventory.json", "NOTICE.txt"):
                add_file(archive, notices, Path(file), "notices")
            for file in sorted(git_files(ROOT)):
                if (str(file).startswith("ci/artcraft-")
                        or str(file) in {"LICENSE", "app/src/main/assets/artcraft.py"}):
                    add_file(archive, ROOT, file)
            add_file(archive, ROOT, Path(".github/workflows/editor-store.yml"))
            tree(archive, editor, "editor", pin["source"], editor=True)
            for key in ("craft-fonts", "craft-i18n"):
                if key in inventory:
                    tree(archive, editor.parent / key, key, inventory[key])
            dependencies(archive, name, editor, inventory)


def bundle(name, editor, notices, dest):
    # A later check can reject any one of hundreds of dependencies. Make a
    # finished archive visible only after all of them have been validated.
    with tempfile.NamedTemporaryFile(dir=dest.parent) as raw:
        write_bundle(name, editor, notices, raw)
        raw.flush()
        os.link(raw.name, dest)
    print(name, "source archive", dest, dest.stat().st_size, "bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=sorted(PINS))
    parser.add_argument("checkout", type=Path)
    parser.add_argument("notices", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--replay", type=Path, metavar="SAVED_BUILD_JSONL",
                        help="Regenerate prepared sources and verify cached notices without rebuilding")
    args = parser.parse_args()
    editor = args.checkout.resolve(strict=True)
    notices = args.notices.resolve(strict=True)
    os.environ["CARGO_NET_GIT_FETCH_WITH_CLI"] = "true"
    os.environ["CARGO_NET_RETRY"] = "5"
    if args.replay:
        replay(args.name, editor, notices, args.replay)
    bundle(args.name, editor, notices, args.dest)
