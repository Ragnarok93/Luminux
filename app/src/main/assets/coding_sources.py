# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve stable ARM64 Linux CLI archives without executing npm install scripts."""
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


def resolve(app, get_json):
    """Return a tar.gz URL, hex digest and path relative to the extraction root.

    Keep the directory layout intact for Codex helpers and Freebuff's WASM file.
    The caller enforces transport limits, checks the digest and validates the ELF.
    """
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
