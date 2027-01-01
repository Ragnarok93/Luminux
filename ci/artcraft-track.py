#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Plan only new, publisher-authenticated ARM64 editor builds in a scratch checkout.

Stdout is a JSON list of editor IDs for an Actions matrix. Never executes the
candidate's code. A plan is not an approval to publish an editor. Build, test
and validate notices in separate jobs before promoting any changed digest.
"""
import argparse
import contextlib
from email.parser import Parser
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import tomllib
import urllib.request

HERE = Path(__file__).resolve().parent
CATALOG = HERE.parent / "app/src/main/assets/artcraft.py"
PINS = HERE / "artcraft-pins.json"
WORKER = runpy.run_path(str(CATALOG))
SOURCE = runpy.run_path(str(HERE / "artcraft-source.py"))
APT = "https://getartcraft.com/apt/dists/stable/"
GH = "https://api.github.com/repos/storytold/"
VERSION = r"(?:0|[1-9][0-9]{0,6})"
STABLE = re.compile(rf"{VERSION}\.{VERSION}\.{VERSION}")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Luminux-Release-Tracker/1"})
    with urllib.request.urlopen(req, timeout=30) as response:
        data = response.read(4 * 1024**2)
        if response.status != 200 or response.geturl() != url or len(data) >= 4 * 1024**2:
            raise ValueError("Unexpected release metadata")
        return data


def signed_packages(folder):
    # Reuse the guest worker's public key. Verify the signed text itself,
    # rather than parsing an unsigned portion of the downloaded response.
    worker = (HERE.parent / "tools/apt.sh").read_text().split("artcraft_index() {", 1)[1].split("\n}", 1)[0]
    key = worker.split("<<'ARTCRAFT_KEY'\n", 1)[1].split("\nARTCRAFT_KEY\n", 1)[0]
    pin, = re.findall(r"^ +pin=([A-F0-9]{40})$", worker, re.M)
    gpg = ["gpg", "--batch", "--no-options", "--homedir", str(folder)]
    ring = folder / "publisher.gpg"
    subprocess.run([*gpg, "--output", str(ring), "--dearmor"], input=(key + "\n").encode(), check=True)
    result = subprocess.run([*gpg, "--no-default-keyring", "--keyring", str(ring), "--no-auto-key-retrieve",
                             "--status-fd", "2", "--decrypt"], input=fetch(APT + "InRelease"),
                            capture_output=True, check=True)
    status = result.stderr.decode(errors="replace").splitlines()
    valid = [s.split()[-1] for s in status if s.startswith("[GNUPG:] VALIDSIG ")]
    if valid != [pin] or any(s.startswith(("[GNUPG:] REVKEYSIG ", "[GNUPG:] EXPKEYSIG ",
                                         "[GNUPG:] EXPSIG ", "[GNUPG:] BADSIG ")) for s in status):
        raise ValueError("Unexpected ArtCraft signing identity or expired signature")
    release = Parser().parsestr(result.stdout.decode())
    if release["Origin"] != "ArtCraft" or release["Suite"] != "stable":
        raise ValueError("Wrong publisher or release channel")
    index = "main/binary-arm64/Packages"
    expected, = [s.split() for s in release["SHA256"].splitlines() if s.endswith(" " + index)]
    packages = fetch(APT + index)
    if expected != [hashlib.sha256(packages).hexdigest(), str(len(packages)), index]:
        raise ValueError("The ARM64 index differs from the signed release")
    return [Parser().parsestr(p) for p in packages.decode().split("\n\n") if p.strip()]


def candidate(key, previous, pin, rows):
    """Check all three bindings, including tag or asset replacement at the same version."""
    base = GH + key
    release = json.loads(fetch(base + "/releases/latest"))
    tag = release["tag_name"]
    version = tag.removeprefix("v")
    if (not STABLE.fullmatch(version) or tag != "v" + version or release["draft"] is not False
            or release["prerelease"] is not False or release["html_url"] != f"https://github.com/storytold/{key}/releases/tag/{tag}"):
        raise ValueError("Expected the publisher's stable version tag")
    ref = json.loads(fetch(base + "/git/ref/tags/" + tag))
    commit = release["target_commitish"]
    if (ref["ref"] != "refs/tags/" + tag or ref["object"]["type"] != "commit"
            or not re.fullmatch("[a-f0-9]{40}", commit) or ref["object"]["sha"] != commit):
        raise ValueError("Release commit does not match its tag")
    asset_name = f"{key}-{version}-linux-aarch64.deb"
    asset, = [a for a in release["assets"] if a["name"] == asset_name]
    updated = previous._replace(version=version, size=asset["size"], sha256=asset["digest"].removeprefix("sha256:"))
    if (asset["state"] != "uploaded" or asset["browser_download_url"] != updated.url
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", asset["digest"])
            or type(updated.size) is not int or not 0 < updated.size < 512 * 1024**2):
        raise ValueError("Unexpected ARM64 asset")
    row, = [p for p in rows if p["Package"] == key and p["Version"] == version + "-1"]
    if (row["Architecture"] != "arm64" or row["Size"] != str(updated.size) or row["SHA256"] != updated.sha256
            or row["Filename"] != f"pool/main/{key}/{asset_name}"):
        raise ValueError("Signed APT and GitHub assets disagree")
    if previous.version != pin["version"]:
        raise ValueError("Store and source versions disagree")
    if version == previous.version:
        if updated != previous or pin["source"] != commit:
            raise ValueError("Previously accepted tag or package changed")
        return None
    if tuple(map(int, version.split("."))) < tuple(map(int, previous.version.split("."))):
        raise ValueError("Publisher version went backwards")
    return updated, commit


def source_pin(key, release, commit, previous, checkout):
    """Use the editor's own UI dependency rather than the first transitive craft-libs copy."""
    if SOURCE["git"](checkout, "rev-parse", "HEAD") != commit:
        raise ValueError("Checkout did not resolve to the release target")
    if any(row.startswith(("120000 ", "160000 ")) for row in SOURCE["git"](checkout, "ls-files", "-s").splitlines()):
        raise ValueError("Review newly introduced symbolic links or submodules")
    workspace = tomllib.loads((checkout / "Cargo.toml").read_text())["workspace"]["package"]
    minimum = tuple(map(int, workspace.get("rust-version", "0.0").split(".")))
    if (workspace["version"] != release.version or workspace["license"] != "MIT OR Apache-2.0"
            or not (checkout / "LICENSE-MIT").is_file() or minimum > (1, 100, 0)):
        raise ValueError("Review version, build toolchain or license changes")
    toolchain = checkout / "rust-toolchain.toml"
    if toolchain.exists() and tomllib.loads(toolchain.read_text())["toolchain"]["channel"] != "1.100.0":
        raise ValueError("Review changed toolchain")
    lock = (checkout / "Cargo.lock").read_bytes()
    packages = tomllib.loads(lock.decode())["package"]
    SOURCE["validate_dependencies"](packages)
    editor, = [p for p in packages if p["name"] == key]
    ui, = [p for p in packages if p["name"] == "craft-ui"]
    menu = [p["source"] for p in packages if p["name"] == "craft-menu"]
    if (editor["version"] != release.version or "source" in editor
            or not ui["source"].startswith("git+https://github.com/storytold/craft-libs?rev=")
            or menu != ([ui["source"]] if previous["menu"] else [])):
        raise ValueError("Review changed editor or menu API")
    result = {"version": release.version}
    workflow = (checkout / ".github/workflows/release.yml").read_text()
    fonts = re.findall(r"^ +craft-fonts-ref: (\S+) *$", workflow, re.M)
    if len(fonts) != int("fonts" in previous) or (fonts and not re.fullmatch("[a-f0-9]{40}", fonts[0])):
        raise ValueError("Review changed font packaging")
    if fonts:
        result["fonts"] = fonts[0]
    SOURCE["git"](checkout, "apply", "--check", str(HERE / "artcraft-patches" / (key + ".patch")))
    result.update(source=commit, framework=ui["source"].split("#")[1],
                  lock=hashlib.sha256(lock).hexdigest(), menu=bool(menu))
    return result


def validate_release(key, updated, commit, pin):
    with tempfile.TemporaryDirectory() as temp:
        checkout = Path(temp)
        # The Store worker bounds download size, checks SHA-256 before opening
        # the .deb and verifies Package, Architecture and Version without installing.
        with contextlib.redirect_stdout(sys.stderr):
            WORKER["download"](key, updated, checkout / "app.deb")
        editor = checkout / "source"
        editor.mkdir()
        git = SOURCE["git"]
        git(editor, "init", "--quiet")
        git(editor, "fetch", "--quiet", "--no-tags", "--depth=1",
            f"https://github.com/storytold/{key}.git", "refs/tags/v" + updated.version)
        if git(editor, "rev-parse", "FETCH_HEAD^{commit}") != commit:
            raise ValueError("Tag moved while downloading the publisher package")
        git(editor, "checkout", "--quiet", "--detach", commit)
        return source_pin(key, updated, commit, pin, editor)


def update_catalog(text, old, new):
    def fields(release):
        return f'"{release.version}", {release.size},\n        "{release.sha256}")'
    if text.count(fields(old)) != 1:
        raise ValueError("Store catalog format changed")
    return text.replace(fields(old), fields(new))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Report changed editors without updating either file")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        packages = signed_packages(Path(temp))
    catalog = CATALOG.read_text()
    pins = json.loads(PINS.read_text())
    changes = []
    for key, pin in sorted(pins.items()):
        previous = WORKER["RELEASES"][key]
        next_release = candidate(key, previous, pin, packages)
        if next_release is not None:
            updated, commit = next_release
            pins[key] = validate_release(key, updated, commit, pin)
            catalog = update_catalog(catalog, previous, updated)
            changes.append(key)
    if changes and not args.check:
        # Nothing is written until all changed releases pass validation.
        CATALOG.write_text(catalog)
        PINS.write_text(json.dumps(pins, indent=2) + "\n")
    print(json.dumps(changes))


if __name__ == "__main__":
    main()
