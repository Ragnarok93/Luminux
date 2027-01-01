#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Create a deterministic editor bundle and the corresponding Store row.

The private integration test signs the catalog with a disposable key.
Deployment has its own isolated approval and signature step.
"""
import argparse
import base64
import gzip
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile
import time

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
API = runpy.run_path(str(ASSETS / "artcraft_delivery.py"))
RELEASES = API["RELEASES"]


def publisher(key):
    release = RELEASES[key]
    with tempfile.TemporaryDirectory() as tmp:
        deb = Path(tmp) / "publisher.deb"
        runpy.run_path(str(ASSETS / "artcraft.py"))["download"](key, release, deb)
        subprocess.run(["dpkg-deb", "--extract", deb, tmp], check=True)
        file = Path(tmp) / "usr/bin" / key
        if not file.is_file() or file.is_symlink():
            raise ValueError("Publisher executable missing")
        return API["digest"](file)


def bundle(key, folder, notices, dest):
    with dest.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0,
                                                compresslevel=4) as compressed:
        with tarfile.open(mode="w|", fileobj=compressed, format=tarfile.USTAR_FORMAT) as archive:
            for path in (folder / key, notices / "NOTICE.txt", notices / "inventory.json"):
                if not path.is_file() or path.is_symlink():
                    raise ValueError(f"Invalid bundle input {path.name}")
                info = tarfile.TarInfo(path.name)
                info.size = path.stat().st_size
                info.mode = 0o700 if path.name == key else 0o600
                with path.open("rb") as file:
                    archive.addfile(info, file)


def test_catalog(row, dest):
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "private"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-out", key], check=True,
                       stderr=subprocess.DEVNULL)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", dest / "catalog.pem"], check=True)
        payload = json.dumps(dict(schema=1, generation=int(time.time()), editors=[row]),
                             sort_keys=True, separators=(",", ":")).encode()
        signature = subprocess.check_output(["openssl", "dgst", "-sha256", "-sign", key],
                                            input=API["DOMAIN"] + payload)
        signed = dict(payload=base64.b64encode(payload).decode(), signature=base64.b64encode(signature).decode())
        (dest / "artcraft_catalog.json").write_text(json.dumps(signed))


def assemble(name):
    release = RELEASES[name]
    folder = Path("overlay/opt/luminux-artcraft") / name / (release.version + "-1")
    receipt = json.loads((folder / "verified.json").read_text())
    binary = folder / name
    digest = API["digest"](binary)
    if receipt != dict(package=name, version=release.version + "-1", schema=1,
                       publisher=release.sha256, editor=digest, protocol="cutefish-main-menu-v1"):
        raise ValueError("Mismatched editor and publisher")
    asset = Path("editor.gz")
    bundle(name, folder, Path("notices"), asset)
    row = dict(key=name, version=receipt["version"], deb=release.sha256, publisher=publisher(name),
               editor=digest, protocol=receipt["protocol"], size=binary.stat().st_size,
               asset=asset.name, packed=asset.stat().st_size, archive=API["digest"](asset))
    Path("row.json").write_text(json.dumps(row, sort_keys=True) + "\n")
    test_catalog(row, Path("."))
    print("Paired release and editor", row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("editor", choices=sorted(RELEASES))
    assemble(parser.parse_args().editor)
