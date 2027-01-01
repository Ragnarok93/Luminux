# SPDX-License-Identifier: GPL-3.0-or-later
"""ArtCraft releases shared by the Cutefish catalog and the private APT worker."""
from pathlib import Path
from typing import NamedTuple


class Release(NamedTuple):
    name: str
    summary: str
    counterpart: str
    category: str
    version: str
    size: int
    sha256: str

    @property
    def url(self):
        slug = self.name.lower()
        return (f"https://github.com/storytold/{slug}/releases/download/v{self.version}/"
                f"{slug}-{self.version}-linux-aarch64.deb")


# GitHub release asset sizes and SHA-256 digests. Update together after
# checking the corresponding Debian control files and desktop IDs.
RELEASES = {
    "photocraft": Release("PhotoCraft", "Edit photos with layers, masks and brushes.",
        "Photoshop", "Graphics", "0.25.0", 256286598,
        "e03ce6d551c681e62c2d73ca03047dce8d9ed7ee789476c4fe4b82365f04aaf9"),
    "vectorcraft": Release("VectorCraft", "Draw vector illustrations and logos.",
        "Illustrator", "Graphics", "0.27.0", 252412544,
        "1ab83883aa1131db5e2a906f6b7ea94af156c20db623b2406058a86f2f4c854c"),
    "filmcraft": Release("FilmCraft", "Cut and color video on a multitrack timeline.",
        "Premiere Pro", "Audio & Video", "0.21.1", 120121190,
        "1a232d78903eb30074a908ba59f9702d16f12e9a150defb48b533e0fa551f38e"),
    "lightcraft": Release("LightCraft", "Organize photos and develop RAW images.",
        "Lightroom", "Graphics", "0.24.0", 169641122,
        "74b39f30a56f53fa55ab541ce49465fe90e538f7b8097055d056b63cf1bf09a0"),
    "effectcraft": Release("EffectCraft", "Create motion graphics and visual effects.",
        "After Effects", "Audio & Video", "0.27.0", 114109282,
        "33e9023f6de8a64b43cd897b849ae9b5bdec19e798e9bb5dd1fcd8e0273dbe24"),
    "designcraft": Release("DesignCraft", "Lay out pages for print and digital publishing.",
        "InDesign", "Productivity", "0.23.0", 182367746,
        "43cbe41761af5a06d935337c5efc65619221fab5c2d7edc2eda20e008c8122c5"),
    "pdfcraft": Release("PdfCraft", "Read, combine and organize PDF documents.",
        "Acrobat Pro", "Productivity", "0.23.2", 159680126,
        "c517611dc792d00a3def4e4947e02758b741494972a1722a4e49d4520d1d66fc"),
    "anicraft": Release("AniCraft", "Animate 2D vector artwork.",
        "Animate", "Graphics", "0.4.0", 40045992,
        "638b696c49860ea7ae9cd2f9f205acb56e0e999b7705b98a4034b8a6edb82b41"),
    "texturecraft": Release("TextureCraft", "Paint textures on 3D models.",
        "Substance 3D Painter", "Graphics", "0.7.4", 70451954,
        "8013452af657bc13d8603a981b254e7004965c94bfe3397ce7724df4b94def9a"),
    "materialcraft": Release("MaterialCraft", "Build procedural materials with nodes.",
        "Substance 3D Designer", "Graphics", "0.5.0", 87708504,
        "bd3490ea356838a6e97f25929b9924d46ae010ab129aa282a2e911aafe4b5d69"),
}


def install_release(key, metadata):
    """Select a newer release only from the worker's authenticated APT stanza."""
    from email.parser import Parser
    import re

    pinned = RELEASES[key]
    if not metadata:
        return pinned
    row = Parser().parsestr(metadata)
    fields = ("Package", "Architecture", "Version", "Filename", "Size", "SHA256")
    if (row.defects or row.get_payload().strip()
            or any(len(row.get_all(field, [])) != 1 for field in fields)):
        raise ValueError("Invalid ArtCraft candidate")
    number = r"(?:0|[1-9][0-9]{0,6})"
    match = re.fullmatch(rf"({number}\.{number}\.{number})-1", row["Version"])
    if not match:
        raise ValueError("Unexpected ArtCraft version")
    version = match[1]
    if (row["Package"] != key or row["Architecture"] != "arm64"
            or row["Filename"] != f"pool/main/{key}/{key}-{version}-linux-aarch64.deb"
            or not re.fullmatch(r"[1-9][0-9]{0,8}", row["Size"])
            or int(row["Size"]) >= 512 * 1024**2
            or not re.fullmatch(r"[0-9a-f]{64}", row["SHA256"])):
        raise ValueError("Unexpected ArtCraft candidate")
    candidate = pinned._replace(version=version, size=int(row["Size"]), sha256=row["SHA256"])
    if version == pinned.version and candidate != pinned:
        raise ValueError("ArtCraft release changed at the same version")
    if tuple(map(int, version.split("."))) > tuple(map(int, pinned.version.split("."))):
        return candidate
    return pinned


def check_package(path, key, release):
    import subprocess

    # Only inspect authenticated bytes with dpkg-deb. Stable upstream
    # packages are built with nFPM's Debian revision 1.
    for field, expected in (("Package", key), ("Architecture", "arm64"),
                            ("Version", release.version + "-1")):
        actual = subprocess.check_output(["dpkg-deb", "-f", path, field], text=True).strip()
        if actual != expected:
            raise ValueError(f"Unexpected ArtCraft package {field}")


def download(key, release, path):
    import errno
    import hashlib
    import http.client
    import shutil
    import time
    import urllib.request
    from urllib.parse import urlsplit

    class ReleaseRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            url = urlsplit(newurl)
            if url.scheme != "https" or url.netloc not in {"github.com", "release-assets.githubusercontent.com",
                                                          "objects.githubusercontent.com"}:
                raise ValueError("Unexpected release redirect")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    if shutil.disk_usage("/").free < 2 * 1024**3 or shutil.disk_usage(path.parent).free < release.size:
        raise SystemExit(102)
    digest = hashlib.sha256()
    total, reported = 0, -1
    deadline = time.monotonic() + 1200
    try:
        opener = urllib.request.build_opener(ReleaseRedirect())
        with opener.open(release.url, timeout=45) as response, path.open("xb") as target:
            if response.status != 200:
                raise ValueError("Unexpected release response")
            while block := response.read(1024 * 1024):
                if time.monotonic() > deadline:
                    raise TimeoutError()
                total += len(block)
                if total > release.size:
                    raise ValueError("Oversize ArtCraft package")
                digest.update(block)
                target.write(block)
                percent = total * 100 // release.size
                if percent != reported:
                    print(f"LUMINUX_STORE_ARTCRAFT_{percent}", flush=True)
                    reported = percent
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(102 if getattr(exc, "errno", None) == errno.ENOSPC else 101) from None
    if total != release.size or digest.hexdigest() != release.sha256:
        raise ValueError("ArtCraft checksum mismatch")
    check_package(path, key, release)


def verify(key, release):
    import os
    import subprocess

    status = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${db:Status-Status} ${Architecture} ${Version}", key + ":arm64"],
        text=True)
    desktop = Path(f"/usr/share/applications/ai.storyteller.{key}.desktop")
    exe = Path("/usr/bin") / key
    if (status != f"installed arm64 {release.version}-1" or not desktop.is_file()
            or not exe.is_file() or not os.access(exe, os.X_OK)):
        raise ValueError("Incomplete ArtCraft installation")
    with exe.open("rb") as source:
        header = source.read(20)
    if header[:6] != b"\x7fELF\x02\x01" or header[18:] != b"\xb7\x00":
        raise ValueError("Invalid ArtCraft executable")
    # Session aliases rely on the publisher using a bare command. Verify
    # the field code, so an upstream change cannot silently bypass the patch.
    field = {"anicraft": "%f", "pdfcraft": "%U"}.get(key, "%F")
    if f"Exec={key} {field}" not in desktop.read_text().splitlines():
        raise ValueError("Unexpected ArtCraft desktop command")
    print(f"Verified {release.name} {release.version} (ARM64).")


def package_states():
    import subprocess

    rows = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package} ${Architecture} ${db:Status-Want} ${db:Status-Status}\n"],
        text=True, timeout=15)
    for row in rows.splitlines():
        name, architecture, want, status = row.split(" ")
        if name in RELEASES:
            yield name, architecture, want, status


def fresh_install(key):
    # A stale Store request must never replace an installed, held or local
    # package. Updates belong to the separate, version-checked updater.
    return (not (Path("/var/lib/luminux-debs") / key).exists()
            and all(name != key or (want != "hold" and status in {"not-installed", "config-files"})
                    for name, _, want, status in package_states()))


def installed():
    """Limit the isolated updater to installed suite members without holds."""
    for name, arch, want, status in package_states():
        if ((arch, want, status) == ("arm64", "install", "installed")
                and Path(f"/usr/share/applications/ai.storyteller.{name}.desktop").is_file()
                and not (Path("/var/lib/luminux-debs") / name).exists()):
            yield name


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["installed"]:
        print(*installed())
        sys.exit(0)
    if len(sys.argv) < 3 or sys.argv[2] not in RELEASES:
        sys.exit(64)
    action, key, *args = sys.argv[1:]
    try:
        if action == "fresh" and not args:
            sys.exit(0 if fresh_install(key) else 100)
        elif action == "download" and len(args) in (1, 2):
            release = install_release(key, Path(args[1]).read_text() if len(args) == 2 else "")
            download(key, release, Path(args[0]))
        elif action == "verify" and len(args) <= 1:
            verify(key, install_release(key, Path(args[0]).read_text() if args else ""))
        else:
            sys.exit(64)
    except ValueError:
        sys.exit(106)
