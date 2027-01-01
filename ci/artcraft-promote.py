#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Trusted main job. Only promote the exact immutable artifacts approved in Git.

Never import, unpack the contents of, or execute a candidate editor or source
tarball in this process. Parse only a bounded JSON receipt and hashed ZIP.
"""
import base64
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
API = runpy.run_path(str(ROOT / "app/src/main/assets/artcraft_delivery.py"))
REPO = "Ragnarok93/Luminux"
APPROVALS = ROOT / "ci/editor-approvals.json"
OUTPUT = Path("publish")
DIGEST = API["HASH"]
MAX = API["MAX_EDITOR"] - 1


def gh(*args, **kwargs):
    return subprocess.run(["gh", *args], check=True, **kwargs)


def github(path):
    return json.loads(gh("api", "repos/" + REPO + "/" + path, stdout=subprocess.PIPE).stdout)


def approve(key, ref):
    if (key not in API["RELEASES"] or set(ref) != {"run", "id", "sha256", "revision"}
            or any(type(ref[f]) is not int or ref[f] <= 0 for f in ("run", "id"))
            or not DIGEST.fullmatch(ref["sha256"]) or not re.fullmatch("[a-f0-9]{40}", ref["revision"])):
        raise ValueError("Unrecognized approval")
    run = github(f"actions/runs/{ref['run']}")
    if (run["path"] != ".github/workflows/editor-store.yml" or run["head_sha"] != ref["revision"]
            or run["head_repository"]["full_name"] != REPO
            or run["head_branch"] not in ("feature/artcraft-store-menus", "main")
            or run["event"] not in ("push", "schedule", "workflow_dispatch")):
        raise ValueError("Unverified build origin")
    jobs = github(f"actions/runs/{ref['run']}/jobs?per_page=100")["jobs"]
    passed = {j["name"] for j in jobs if j["conclusion"] == "success"}
    if not {"policy", "select", "editor (" + key + ")"} <= passed:
        raise ValueError("Store tests did not pass")
    resource = f"actions/artifacts/{ref['id']}"
    artifact = github(resource)
    if (artifact["workflow_run"]["id"] != ref["run"] or artifact["expired"]
            or artifact["name"] != "Reviewed-input-" + key
            or artifact["digest"] != "sha256:" + ref["sha256"]):
        raise ValueError("Artifact was not approved")
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "reviewed.zip"
        with file.open("xb") as dest:
            gh("api", "repos/" + REPO + "/" + resource + "/zip", stdout=dest)
        return check_zip(file, key, ref)


def check_zip(file, key, ref):
    if API["digest"](file) != ref["sha256"]:
        raise ValueError("Changed archive")
    with zipfile.ZipFile(file) as z:
        if sorted(z.namelist()) != ["editor.gz", "row.json", "source.tar.gz"]:
            raise ValueError("Unexpected release files")
        if not 0 < z.getinfo("row.json").file_size <= 32768:
            raise ValueError("Invalid receipt size")
        row = json.loads(z.read("row.json"))
        shots = row.pop("captures")
        if (row["key"] != key or row["revision"] != ref["revision"] or row["run"] != ref["run"]
                or not re.fullmatch(r"[0-9]{1,7}\.[0-9]{1,7}\.[0-9]{1,7}-1", row["version"])
                or not DIGEST.fullmatch(row["deb"]) or not DIGEST.fullmatch(row["source_sha256"])
                or not all(re.fullmatch("[0-9a-f]{40}", row[k]) for k in ("source", "framework"))
                or set(row) != {"key", "version", "publisher", "editor", "size", "archive", "packed",
                                "protocol", "asset", "deb", "source", "source_sha256", "framework", "revision", "run"}
                or not API["match"]({"editors": [row]}, key, row["version"], row["publisher"])):
            raise ValueError("Unexpected review record")
        for mode in ("proot", "chroot"):
            for step in ("01-original", "02-integrated", "03-file", "05-command", "store-03-open"):
                name = f"debian-cutefish-native-artcraft-store-{mode}-wayland-{key}-{step}.png"
                if not DIGEST.fullmatch(shots[name]):
                    raise ValueError("Missing evidence")
        base = f"{key}-{row['version']}"
        for name, suffix, check in (("source.tar.gz", "-source.tar.gz", "source_sha256"),
                                    ("editor.gz", "-arm64.tar.gz", "archive")):
            dest = OUTPUT / (base + suffix)
            if not 64 <= z.getinfo(name).file_size <= MAX:
                raise ValueError("Invalid release size")
            with z.open(name) as src, dest.open("xb") as stream:
                shutil.copyfileobj(src, stream, 1024 * 1024)
            if API["digest"](dest) != row[check]:
                raise ValueError("Unexpected release digest")
            if name == "editor.gz" and dest.stat().st_size != row["packed"]:
                raise ValueError("Invalid editor size")
        row["artifact"] = ref["sha256"]
        row["asset"] = tag() + "/" + base + "-arm64.tar.gz"
        return row


def tag():
    return f"editors-{int(os.environ['GITHUB_RUN_ID'])}.{int(os.environ['GITHUB_RUN_ATTEMPT'])}"


def previous():
    # Never treat a network or authorization error as an empty release.
    command = ["gh", "api", "repos/" + REPO + "/releases/tags/artcraft-v1", "--include"]
    probe = subprocess.run(command, capture_output=True)
    if probe.returncode and re.match(rb"HTTP/\S+ 404 ", probe.stdout):
        return None
    probe.check_returncode()
    release = github("releases/tags/artcraft-v1")
    if not any(f["name"] == "catalog.json" for f in release["assets"]):
        if os.environ["GITHUB_REF"] != "refs/heads/main":
            raise ValueError("Catalog recovery requires the trusted release job")
        # Restore the previous catalog after an interrupted replacement.
        # Use only our release's backup, then verify the signature as usual.
        backups = [a for a in release["assets"] if re.fullmatch(r"backup-\d+\.json", a["name"])]
        if not backups:
            raise ValueError("Missing current and backup catalogs")
        restore = max(backups, key=lambda a: int(a["name"][7:-5]))
        rename(restore["id"], "catalog.json")
    with API["get"](API["CATALOG_URL"]) as response:
        return API["verify"](response.read(API["MAX_CATALOG"] + 1))


def prepare():
    index = previous()
    refs = json.loads(APPROVALS.read_bytes())
    if not refs or (index is None and set(refs) != set(API["RELEASES"])):
        raise ValueError("Initial promotion requires all ten editors")
    OUTPUT.mkdir()
    rows = {(r["key"], r["version"]): r for r in index["editors"]} if index else {}
    changes = []
    for key, ref in refs.items():
        if any(k == key and r.get("artifact") == ref["sha256"] for (k, _), r in rows.items()):
            continue
        row = approve(key, ref)
        changes.append(key)
        rows[key, row["version"]] = row
    if not any(OUTPUT.iterdir()):
        print("All approved artifacts already published")
        return
    generation = max(int(time.time()), index["generation"] + 1 if index else 1)
    payload = dict(schema=1, generation=generation, editors=[rows[k] for k in sorted(rows)])
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    if len(data) * 4 // 3 + 1024 > API["MAX_CATALOG"]:
        raise ValueError("Index limit reached. Review the supported release window.")
    Path("catalog.payload").write_bytes(data)
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        print("publish=true", file=stream)
        print("changed=" + json.dumps(changes), file=stream)
        print(f"previous={index['generation'] if index else 0}", file=stream)


def rename(identifier, name):
    gh("api", "--silent", "--method", "PATCH", f"repos/{REPO}/releases/assets/{int(identifier)}",
       "-f", "name=" + name)


def replace_catalog(generation):
    # Stage the new signed index before altering the public name. Preserve
    # the last verified index for recovery across job cancellation.
    pending = Path(tag() + ".json")
    shutil.copyfile("catalog.json", pending)
    gh("release", "upload", "artcraft-v1", str(pending))
    files = {a["name"]: a for a in github("releases/tags/artcraft-v1")["assets"]}
    new, old = files[pending.name], files["catalog.json"]
    if new["digest"] != "sha256:" + API["digest"](pending) or new["state"] != "uploaded":
        raise ValueError("Unverified replacement catalog")
    rename(old["id"], f"backup-{generation}.json")
    try:
        rename(new["id"], "catalog.json")
    except subprocess.CalledProcessError:
        rename(old["id"], "catalog.json")
        raise
    for name, asset in files.items():
        if re.fullmatch(r"backup-\d+\.json", name):
            gh("api", "--silent", "--method", "DELETE", f"repos/{REPO}/releases/assets/{asset['id']}")


def publish():
    data = Path("catalog.payload").read_bytes()
    signature = Path("catalog.sig").read_bytes()
    envelope = dict(payload=base64.b64encode(data).decode(), signature=base64.b64encode(signature).decode())
    raw = json.dumps(envelope, sort_keys=True).encode()
    index = API["verify"](raw)
    old = previous()
    if (old["generation"] if old else 0) != int(os.environ["PREVIOUS"]):
        raise ValueError("Catalog changed during promotion")
    Path("catalog.json").write_bytes(raw)
    args = ["--prerelease", "--latest=false", "--target", os.environ["GITHUB_SHA"]]
    gh("release", "create", tag(), *args, "--title", "Cutefish editor builds for Linux ARM64",
       "--notes", "Unofficial Luminux builds based on Storytold editors with native Cutefish menus. "
       "The matching -source.tar.gz archives include build instructions, changes, licenses and dependency sources. "
       "Each -arm64.tar.gz contains the editor, notices and dependency inventory. GPL-3.0-or-later.",
       *map(str, sorted(OUTPUT.iterdir())))
    release = github("releases/tags/" + tag())
    assets = {a["name"]: a["digest"] for a in release["assets"] if a["state"] == "uploaded"}
    for path in OUTPUT.iterdir():
        if assets.get(path.name) != "sha256:" + API["digest"](path):
            raise ValueError("Published bytes differ from approved candidate")
    if old:
        replace_catalog(old["generation"])
    else:
        gh("release", "create", "artcraft-v1", *args, "--title", "Cutefish editor catalog",
           "--notes", "Signed Luminux index for the Cutefish App Store. See the editor releases for sources.",
           "catalog.json")
    for delay in (1, 3, 8, 15, 30, 60):
        time.sleep(delay)
        try:
            with API["get"](API["CATALOG_URL"]) as response:
                if API["verify"](response.read(API["MAX_CATALOG"] + 1)) == index:
                    print("Verified public editor index", index["generation"])
                    return
        except API["ERRORS"]:
            pass
    raise ValueError("Could not verify the public catalog")


if __name__ == "__main__":
    if os.environ["GITHUB_REPOSITORY"] != REPO:
        raise SystemExit("Wrong repository")
    if sys.argv[1:] == ["preflight"]:
        prepare()
    elif os.environ["GITHUB_REF"] == "refs/heads/main":
        {"prepare": prepare, "publish": publish}[sys.argv[1]]()
    else:
        raise SystemExit("Promotion requires the trusted main branch")
