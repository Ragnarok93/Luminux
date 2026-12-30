# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve stable ARM64 Linux archives without running publisher install scripts."""
import base64
import re

REGISTRY = "https://registry.npmjs.org"
PACKAGES = {
    "claude": ("@anthropic-ai/claude-code-linux-arm64", "package/claude"),
    "codex": ("@openai/codex", "package/vendor/aarch64-unknown-linux-musl/bin/codex"),
    "freebuff": ("freebuff", "freebuff"),
    "opencode": ("@opencode/cli-linux-arm64", "package/bin/opencode"),
}
STABLE = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")
AGY_MANIFEST = ("https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
                "/manifests/linux_arm64.json")
AGY_ARCHIVE = re.compile(
    r"https://storage\.googleapis\.com/antigravity-public/antigravity-cli/"
    rf"({STABLE.pattern})-[1-9][0-9]{{0,18}}/linux-arm/cli_linux_arm64\.tar\.gz")
OPENCODE_RELEASE = "https://api.github.com/repos/anomalyco/opencode/releases/latest"
OPENCODE_DEB = "opencode-desktop-linux-arm64.deb"


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("Missing or invalid package metadata.")
    return value


def _release(get_json, name, tag="latest"):
    # Only fixed package names and validated versions may reach the registry.
    doc = _object(get_json(f"{REGISTRY}/{name}/{tag}"))
    if doc.get("name") != name or (tag != "latest" and doc.get("version") != tag):
        raise ValueError("The registry returned a different package or version.")
    for field, expected in (("os", "linux"), ("cpu", "arm64")):
        if field in doc and (not isinstance(doc[field], list) or expected not in doc[field]):
            raise ValueError("The package does not support ARM64 Linux.")
    return doc


def _antigravity(get_json):
    # Google ships the agy command as "antigravity" in a glibc tarball.
    # Bind the checksum to the exact product, platform and release path.
    doc = _object(get_json(AGY_MANIFEST))
    url, digest = doc.get("url"), doc.get("sha512")
    match = AGY_ARCHIVE.fullmatch(url) if isinstance(url, str) else None
    if not match or doc.get("version") != match[1]:
        raise ValueError("Unexpected Antigravity CLI archive or version.")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{128}", digest):
        raise ValueError("Missing or invalid Antigravity CLI SHA-512 checksum.")
    return dict(version=match[1], url=url, digest=digest.lower(), executable="antigravity")


def _opencode_desktop(get_json):
    # The CLI npm package is separate. Use the Debian asset's own SHA-256
    # and keep the download pinned to this exact stable GitHub release.
    doc = _object(get_json(OPENCODE_RELEASE))
    tag, assets = doc.get("tag_name"), doc.get("assets")
    if (not isinstance(tag, str) or not tag.startswith("v") or not STABLE.fullmatch(tag[1:])
            or doc.get("draft") is not False or doc.get("prerelease") is not False
            or not isinstance(assets, list)):
        raise ValueError("No stable OpenCode Desktop release available.")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == OPENCODE_DEB]
    if len(matches) != 1:
        raise ValueError("Expected one OpenCode Desktop release for Linux ARM64.")
    asset = matches[0]
    url = f"https://github.com/anomalyco/opencode/releases/download/{tag}/{OPENCODE_DEB}"
    digest, size = asset.get("digest"), asset.get("size")
    if (asset.get("browser_download_url") != url or asset.get("state") != "uploaded"
            or not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
            or type(size) is not int or not 0 < size <= 512 * 1024 * 1024):
        raise ValueError("Invalid OpenCode Desktop archive metadata.")
    return dict(version=tag[1:], url=url, digest=digest[7:], size=size, executable="usr/bin/opencode", format="deb")


def resolve(app, get_json):
    """Return an archive URL, hex digest and path relative to the extraction root.

    Keep the directory layout intact for Codex helpers and Freebuff's WASM file.
    The caller enforces transport limits, checks the digest and validates the ELF.
    """
    if app == "agy":
        return _antigravity(get_json)
    if app == "opencode-desktop":
        return _opencode_desktop(get_json)
    if app not in PACKAGES:
        raise ValueError("Unknown coding tool.")
    name, executable = PACKAGES[app]
    doc = _release(get_json, name)
    version = doc.get("version")
    if not isinstance(version, str) or not STABLE.fullmatch(version):
        raise ValueError("The registry did not return a stable release.")

    if app == "freebuff":
        # npm distributes a JS downloader. Its dist.integrity authenticates
        # only the downloader. The release binary uses a separate checksum.
        digest = _object(doc.get("binaryChecksums")).get("linux-arm64")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise ValueError("Freebuff has no valid ARM64 archive checksum.")
        url = f"https://codebuff.com/api/releases/download/{version}/freebuff-linux-arm64.tar.gz"
        return dict(version=version, url=url, digest=digest.lower(), executable=executable)

    if app == "codex":
        # OpenAI publishes each platform as a version of the same package.
        # The optional dependency is an alias, never a download URL.
        target = version + "-linux-arm64"
        alias = _object(doc.get("optionalDependencies")).get("@openai/codex-linux-arm64")
        if alias != f"npm:{name}@{target}":
            raise ValueError("Codex has no matching Linux ARM64 release.")
        doc = _release(get_json, name, target)

    dist = _object(doc.get("dist"))
    url = f"{REGISTRY}/{name}/-/{name.split('/')[-1]}-{doc['version']}.tgz"
    if dist.get("tarball") != url:
        raise ValueError("Unexpected npm archive location.")
    integrity = dist.get("integrity")
    if not isinstance(integrity, str) or not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", integrity):
        raise ValueError("Missing or invalid npm SHA-512 checksum.")
    digest = base64.b64decode(integrity[7:], validate=True).hex()
    result = dict(version=version, url=url, digest=digest, executable=executable)
    size = dist.get("unpackedSize")
    if type(size) is int and size > 0:
        result["unpacked_size"] = size
    return result
