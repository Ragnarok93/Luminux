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
import tomllib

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


# The Linux target graph includes build dependencies and proc macros but not
# unrelated CLI, test or web-only dependencies. Use the compiler's actual set
# when available, including optional features selected by the release job.
def packages(name, checkout):
    target = checkout / "target/luminux-build.jsonl"
    used = set()
    flags = []
    if target.is_file():
        finished = False
        binary = False
        with target.open() as stream:
            for line in stream:
                msg = json.loads(line)
                if msg.get("reason") == "compiler-artifact":
                    used.add(msg["package_id"])
                    if msg["target"]["name"] == name and "bin" in msg["target"]["kind"]:
                        binary = True
                        flags = msg["features"]
                if msg.get("reason") == "build-finished":
                    finished = msg["success"]
        if not binary or not finished:
            raise ValueError("Incomplete Cargo build output")
    else:
        flags = {"photocraft": ["heif"], "lightcraft": ["heif"], "filmcraft": ["neural-voices"]}.get(name, [])
    cmd = ["cargo", "+1.100.0", "metadata", "--locked", "--format-version=1",
           "--filter-platform=aarch64-unknown-linux-gnu"]
    for feature in sorted(set(flags) - {"default"}):
        cmd.extend(["--features", f"{name}/{feature}"])
    meta = json.loads(subprocess.check_output(cmd, cwd=checkout))
    by_id = {p["id"]: p for p in meta["packages"]}
    if not used:
        graph = {node["id"]: node["deps"] for node in meta["resolve"]["nodes"]}
        pending = [key for key, p in by_id.items() if p["name"] == name and not p["source"]]
        while pending:
            key = pending.pop()
            if key not in used:
                used.add(key)
                pending.extend(d["pkg"] for d in graph[key] if any(k["kind"] != "dev" for k in d["dep_kinds"]))
    resolved = [by_id[key] for key in used]
    if not {name, "luminux-artcraft-wayland"} <= {p["name"] for p in resolved}:
        raise ValueError("Missing editor or menu client in Linux dependency graph")
    return sorted(resolved, key=lambda p: (p["name"], p["version"], p["source"] or ""))


# Collect publisher, font, i18n, library and vendored notices, including
# non-standard names used by epaint, embedded PDF fonts and JPEG encoders.
LEGAL = re.compile(
    r"(^|[-._ ])(licen[sc]es?|notices?|copyrights?|attribution[s]?|ofl|ufl|copying|"
    r"third[-_ ]?party|authors|unlicense|patents|credits|assets|legal)([-._ ]|$)", re.I)
EXCLUDE = {".git", "target", ".github", "node_modules", "__pycache__"}


def notice_paths(root):
    for parent, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE)
        for filename in sorted(files):
            file = Path(parent) / filename
            if (LEGAL.search(filename) or Path(parent).name.lower() in {"licenses", "licences"}):
                if file.suffix.lower() not in {".rs", ".py", ".js", ".c", ".sh", ".html"}:
                    yield file


def git_revision(root):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def package_root(p, checkout):
    cargo = Path(os.environ.get("CARGO_HOME", "~/.cargo")).expanduser().resolve()
    package = Path(p["manifest_path"]).resolve(strict=True).parent
    source = p["source"]
    if not source:
        package.relative_to(checkout)
        return checkout
    if source.startswith("git+https://github.com/storytold/"):
        # A Cargo Git checkout can contain several workspace members.
        relative = package.relative_to(cargo / "git/checkouts")
        return cargo / "git/checkouts" / relative.parts[0] / relative.parts[1]
    if source == "registry+https://github.com/rust-lang/crates.io-index":
        package.relative_to(cargo / "registry/src")
        return package
    raise ValueError(f"Unexpected source for {p['name']}")


def collect(name, checkout, dest):
    pin = PINS[name]
    if any((checkout / "docs/brand").glob("*.png")) or any((checkout / "docs/brand").glob("*.svg")):
        raise ValueError("First prepare the checkout without the suite artwork")
    lock = tomllib.loads((checkout / "Cargo.lock").read_text())["package"]
    sums = {(p["name"], p["version"], p.get("source")): p.get("checksum") for p in lock}
    packages_used = packages(name, checkout)
    manifest = {"schema": 1, "name": name, "version": pin["version"], "source": pin["source"],
                "target": "aarch64-unknown-linux-gnu", "packages": [], "notices": {}}
    texts = {}
    roots = {checkout: "editor"}
    explicit = set()

    def include(label, file):
        data = file.read_bytes()
        if not data or b"\x00" in data:
            raise ValueError(f"Invalid notice {label}")
        digest = hashlib.sha256(data).hexdigest()
        if label in manifest["notices"] and manifest["notices"][label] != digest:
            raise ValueError(f"Conflicting notice {label}")
        manifest["notices"][label] = digest
        texts.setdefault(digest, data.decode("utf-8", errors="backslashreplace"))

    include("Luminux/COPYING", HERE.parent / "LICENSE")
    include("Luminux/upstream-notices", HERE / "artcraft-upstream-notices.txt")
    for subject, rev in (("craft-fonts", pin.get("fonts")),
                         ("craft-i18n", (checkout / "craft-i18n.rev").read_text().strip()
                          if (checkout / "craft-i18n.rev").is_file() else None)):
        if rev:
            path = checkout.parent / subject
            if (subject == "craft-i18n" and not path.exists()
                    and not (checkout / "target/luminux-build.jsonl").exists()):
                # Earlier private smoke builds did not embed the catalogs.
                continue
            if not path.is_dir() or path.is_symlink() or git_revision(path) != rev:
                raise ValueError(f"Missing or mismatched {subject} input")
            roots[path] = f"{subject}@{rev}"
            manifest[subject] = rev
            if subject == "craft-fonts":
                for row in (path / "fonts/manifest.txt").read_text().splitlines():
                    if row.strip() and not row.startswith("#"):
                        explicit.add((path, path / row.split(" | ")[5]))

    for p in packages_used:
        source = p["source"]
        version = f"{p['name']}-{p['version']}"
        package = Path(p["manifest_path"]).resolve(strict=True).parent
        root = package_root(p, checkout)
        if source and source.startswith("git+"):
            if root not in roots:
                if git_revision(root) != source.split("#")[-1]:
                    raise ValueError(f"Unexpected Git revision for {version}")
                roots[root] = source
        elif source:
            roots[root] = f"crates.io/{version}"
        record = {k: p[k] for k in ("name", "version", "authors", "license", "repository", "source")}
        record.update(origin=roots[root], path=str(package.relative_to(root)),
                      checksum=sums[(p["name"], p["version"], source)])
        if p["license_file"]:
            file = (package / p["license_file"]).resolve(strict=True)
            record["license_file"] = str(file.relative_to(root))
            explicit.add((root, file))
        # Metadata is evidence for review, not permission to redistribute
        # proprietary dependencies or to infer terms from a crate's name.
        terms = p["license"] or ""
        if ((not terms and not p["license_file"])
                or re.search(r"LicenseRef-|UNLICENSED|proprietary|noncommercial|CC-BY-N[CD]|AGPL|SSPL|BUSL", terms, re.I)):
            raise ValueError(f"Review licence for {version}: {terms!r}")
        manifest["packages"].append(record)

    for root, label in sorted(roots.items(), key=lambda x: x[1]):
        before = len(manifest["notices"])
        for file in notice_paths(root):
            if file.is_symlink() or not file.is_file() or not file.stat().st_size:
                continue
            if file.suffix.lower() not in {"", ".md", ".txt", ".rst", ".toml", ".org", ".rtf", ".attribution",
                                          ".ofl", ".mit", ".apache", ".0", ".1", ".2"} and not LEGAL.match(file.name):
                continue
            if file.stat().st_size > 4 * 1024 * 1024 or b"\x00" in file.read_bytes():
                continue
            include(f"{label}/{file.relative_to(root)}", file)
        if len(manifest["notices"]) == before and label.startswith("crates.io/"):
            for word in ("README.md", "README", "README.txt"):
                file = root / word
                if file.is_file() and not file.is_symlink() and b"licen" in file.read_bytes().lower():
                    include(f"{label}/{word}", file)
                    break
    for root, file in sorted(explicit, key=lambda pair: str(pair[1])):
        relative = file.resolve(strict=True).relative_to(root)
        include(f"{roots[root]}/{relative}", file)

    doc = [
        f"Unofficial Luminux build based on {name} {pin['version']} by the ArtCraft team.",
        f"https://github.com/storytold/{name}/tree/{pin['source']}",
        "Luminux adds a Cutefish Wayland menu client and removes the suite marks.",
        "This build is independent and is not endorsed by the upstream project.",
        "The combined build is distributed under GPL-3.0-or-later. Its components retain their own terms.",
        "The corresponding source archive accompanies the binary, including the build instructions.",
        "This software is based in part on the work of the Independent JPEG Group.",
        "See inventory.json for exact dependency sources and the SHA-256 of each original notice.",
        "",
        "Rust components (including build tools)",
    ]
    for p in manifest["packages"]:
        doc.append(f"{p['name']} {p['version']} — {p['license'] or p['license_file']} — {', '.join(p['authors'])}")
    labels = {}
    for path, digest in manifest["notices"].items():
        labels.setdefault(digest, []).append(path)
    for digest, data in texts.items():
        doc.extend(["", "=" * 72, *labels[digest], "", data])
    dest.mkdir(parents=True)
    (dest / "NOTICE.txt").write_text("\n".join(doc) + "\n")
    (dest / "inventory.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print("Collected", len(labels), "distinct notices for", len(packages_used), "build components")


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
