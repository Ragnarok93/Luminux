# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve ARM64 desktop apps and stage their private files without installing packages."""
import base64
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile

from coding_sources import STABLE


# Download a bare Packages index over HTTPS. Nothing is added to APT's
# keyrings, source lists, package database or automatic update policy.
REPOSITORIES = {
    "chatgpt": (
        "https://persistent.oaistatic.com/codex-app-prod/linux/deb/",
        "stable",
        re.compile(rf"pool/main/c/chatgpt/chatgpt_({STABLE.pattern})_arm64\.deb")),
    "claude-desktop": (
        "https://downloads.claude.ai/claude-desktop/apt/stable/",
        "stable",
        re.compile(rf"pool/main/c/claude-desktop/claude-desktop_({STABLE.pattern})_arm64\.deb")),
    "antigravity": (
        "https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev/",
        "antigravity-app-debian",
        re.compile(rf"pool/antigravity-app-debian/antigravity-app_({STABLE.pattern})_arm64_[0-9a-f]{{32}}\.deb")),
}
FREEBUFF_FEED = "https://freebuff.com/api/desktop/updates/linux-arm64-deb/latest-linux-arm64.yml"
FREEBUFF_RELEASES = "https://github.com/CodebuffAI/codebuff-community/releases/download"
FREEBUFF_GIT = PurePosixPath("opt/Freebuff/resources/git/libexec/git-core")
PACKAGES = {"freebuff-desktop": "freebuff", "chatgpt": "chatgpt", "claude-desktop": "claude-desktop",
            "antigravity": "antigravity-app", "opencode-desktop": "opencode"}
EXECUTABLES = {
    "freebuff-desktop": "opt/Freebuff/freebuff",
    "chatgpt": "usr/lib/chatgpt/ChatGPT",
    "claude-desktop": "usr/lib/claude-desktop/claude-desktop",
    "antigravity": "opt/Antigravity/antigravity-app",
    "opencode-desktop": "usr/bin/opencode",
}
INDEX_LIMIT = 4 * 1024 * 1024
FIELDS = {"package", "architecture", "version", "filename", "sha256", "size", "installed-size"}


def _index(base, suite):
    return f"{base}dists/{suite}/main/binary-arm64/Packages"


def valid_url(url):
    """Allow only the exact indexes and their versioned ARM64 payloads."""
    for base, suite, pattern in REPOSITORIES.values():
        if url == _index(base, suite) or (url.startswith(base) and pattern.fullmatch(url[len(base):])):
            return True
    return False


def _select(data, package):
    candidates = {}
    for stanza in data.decode("utf-8").replace("\r\n", "\n").split("\n\n"):
        fields = {}
        for line in stanza.split("\n"):
            if line.startswith((" ", "\t")):
                continue  # A description continuation is never a control field.
            name, _, value = line.partition(":")
            name = name.lower()
            if name in FIELDS:
                if name in fields:
                    raise ValueError("Duplicate package metadata field.")
                fields[name] = value.strip()
        version = fields.get("version", "")
        if (fields.get("package") == package and fields.get("architecture") == "arm64"
                and STABLE.fullmatch(version)):
            if version in candidates:
                raise ValueError("Ambiguous desktop package release.")
            candidates[version] = fields
    if not candidates:
        raise ValueError("No stable Linux ARM64 desktop release available.")
    # Repository order is not defined. Validate the newest candidate in
    # full instead of falling back to an older one if its metadata is bad.
    return candidates[max(candidates, key=lambda v: tuple(map(int, v.split("."))))]


def _size(fields, name, limit):
    value = fields.get(name, "")
    if not re.fullmatch(r"[1-9][0-9]{0,9}", value) or int(value) > limit:
        raise ValueError("Invalid desktop package size.")
    return int(value)


def _freebuff(fetch, limit):
    # Freebuff's Debian updater publishes one ARM64 file. Consume only
    # its fixed metadata header, never a YAML object, URL or release notes.
    with fetch(FREEBUFF_FEED) as source:
        data = source.read(65537)
    if len(data) > 65536:
        raise ValueError("Freebuff update metadata exceeded its size limit.")
    lines = data.decode("utf-8").splitlines()
    fields = ("version: ", "files:", "  - url: ", "    sha512: ", "    size: ", "path: ", "sha512: ")
    if len(lines) < len(fields) or any(not line.startswith(field) for field, line in zip(fields, lines)):
        raise ValueError("Unexpected Freebuff update format.")
    version, extra, name, checksum, size, path, digest = (
        line[len(field):] for field, line in zip(fields, lines))
    if (not STABLE.fullmatch(version) or extra or name != f"Freebuff-{version}-linux-arm64.deb"
            or path != name or checksum != digest or not re.fullmatch(r"[A-Za-z0-9+/]{86}==", digest)
            or not re.fullmatch(r"[1-9][0-9]{0,9}", size) or int(size) > limit):
        raise ValueError("Invalid Freebuff Linux ARM64 release.")
    sha512 = base64.b64decode(digest, validate=True)
    if len(sha512) != 64 or base64.b64encode(sha512).decode() != digest:
        raise ValueError("Invalid Freebuff SHA-512 checksum.")
    url = f"{FREEBUFF_RELEASES}/freebuff-desktop-v{version}/{name}"
    return dict(version=version, url=url, digest=sha512.hex(), size=int(size),
                executable=EXECUTABLES["freebuff-desktop"], format="deb")


def resolve(key, fetch):
    from coding_tools import MAX_DOWNLOAD, MAX_EXPANDED
    if key == "freebuff-desktop":
        return _freebuff(fetch, MAX_DOWNLOAD)
    if key not in REPOSITORIES:
        raise ValueError("Unknown desktop repository.")
    base, suite, pattern = REPOSITORIES[key]
    with fetch(_index(base, suite)) as response:
        data = response.read(INDEX_LIMIT + 1)
    if len(data) > INDEX_LIMIT:
        raise ValueError("Desktop package index exceeded its size limit.")
    doc = _select(data, PACKAGES[key])
    match = pattern.fullmatch(doc.get("filename", ""))
    digest = doc.get("sha256", "")
    if not match or match[1] != doc["version"] or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise ValueError("Unexpected desktop package location or SHA-256 checksum.")
    return dict(version=doc["version"], url=base + doc["filename"], digest=digest.lower(),
                size=_size(doc, "size", MAX_DOWNLOAD),
                unpacked_size=1024 * _size(doc, "installed-size", MAX_EXPANDED // 1024),
                executable=EXECUTABLES[key], format="deb")


def _selected(key, path):
    if path.name == "chrome-sandbox":
        return False
    if key == "opencode-desktop":
        return (str(path) == EXECUTABLES[key] or
                (path.is_relative_to("usr/share/opencode") and path.name != "apparmor-profile"))
    return path.is_relative_to(PurePosixPath(EXECUTABLES[key]).parent)


def _unpack(key, stream, dest):
    from coding_tools import MAX_EXPANDED, space
    expanded = 0
    aliases = []
    with tarfile.open(fileobj=stream, mode="r|", bufsize=256 * 1024) as payload:
        for index, member in enumerate(payload):
            path = PurePosixPath(member.name)
            expanded += member.size
            if (index >= 20000 or member.size < 0 or expanded > MAX_EXPANDED or member.issparse()
                    or path.is_absolute() or ".." in path.parts or len(path.parts) > 80 or len(member.name) > 1024):
                raise ValueError("Invalid path or size in desktop package.")
            if member.isdir() or not _selected(key, path):
                continue
            # Git ships local command aliases. Create none until the
            # last regular file is written, so extraction cannot follow one.
            if key == "freebuff-desktop" and member.issym() and path.parent == FREEBUFF_GIT:
                if (member.size or len(aliases) >= 256 or not re.fullmatch(r"git-[a-z0-9-]{1,96}", path.name)
                        or member.linkname not in ("git", "git-remote-http")):
                    raise ValueError("Unexpected bundled Git alias.")
                aliases.append((path, member.linkname))
                continue
            target = dest / path
            if not member.isfile() or not target.resolve().is_relative_to(dest):
                raise ValueError("Unsafe file in desktop package.")
            space(dest, member.size)
            target.parent.mkdir(parents=True, exist_ok=True)
            with payload.extractfile(member) as src, target.open("xb") as out:
                shutil.copyfileobj(src, out, 512 * 1024)
                if out.tell() != member.size:
                    raise ValueError("Incomplete desktop package.")
            target.chmod(0o700 if member.mode & 0o111 else 0o600)
    for path, name in aliases:
        alias = dest / path
        if not alias.with_name(name).is_file() or alias.with_name(name).is_symlink():
            raise ValueError("Missing bundled Git alias target.")
        alias.symlink_to(name)


def extract(key, archive, dest, info):
    """Unpack a download whose digest was checked by the Store, without running maintainer scripts."""
    from coding_tools import MAX_DOWNLOAD, binary
    size = archive.stat().st_size
    if (key not in EXECUTABLES or info.get("format") != "deb" or info.get("executable") != EXECUTABLES[key]
            or not 0 < size <= MAX_DOWNLOAD or size != info.get("size") or archive.is_symlink()
            or dest.is_symlink() or any(dest.iterdir())):
        raise ValueError("Invalid desktop package or staging directory.")
    dest = dest.resolve(strict=True)
    package = str(archive.resolve(strict=True))
    expected = f"{PACKAGES[key]} {info['version']} arm64"
    control = subprocess.check_output(
        ["/usr/bin/dpkg-deb", "--show", "--showformat=${Package} ${Version} ${Architecture}", package],
        stderr=subprocess.DEVNULL, timeout=30)
    if control.rstrip(b"\n") != expected.encode():
        raise ValueError("The desktop package does not match its release.")
    # Stream the filesystem payload only. Ignore external symlinks,
    # package launchers, service definitions and system configuration.
    with subprocess.Popen(["/usr/bin/dpkg-deb", "--fsys-tarfile", package],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        with proc.stdout:
            _unpack(key, proc.stdout, dest)
            if len(proc.stdout.read(1024 * 1024 + 1)) > 1024 * 1024:
                raise ValueError("Excessive desktop archive padding.")
        if proc.wait():
            raise ValueError("Could not unpack the desktop release.")
    exe = EXECUTABLES[key]
    binary(dest, exe)
    if key == "opencode-desktop":
        binary(dest, "usr/share/opencode/opencode-cli")
    else:
        resources = (dest / exe).parent / "resources"
        if not (resources / "app.asar").is_file():
            raise ValueError("Missing desktop application resources.")
        if key == "antigravity":
            binary(resources, "bin/language_server")
        elif key == "chatgpt":
            binary(resources, "codex")
        elif key == "freebuff-desktop":
            binary(resources, "bun/bun")
            binary(resources, "git/bin/git")
    return exe
