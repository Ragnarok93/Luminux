#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline fixtures for standalone Linux ARM64 release resolution."""
import base64
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
from coding_sources import resolve


REGISTRY = "https://registry.npmjs.org"
HASH = bytes(range(192, 256))
SRI = "sha512-" + base64.b64encode(HASH).decode("ascii")


def native(name, version="2.1.358"):
    return dict(name=name, version=version, os=["linux"], cpu=["arm64"], dist=dict(
        tarball=f"{REGISTRY}/{name}/-/{name.split('/')[-1]}-{version}.tgz",
        integrity=SRI, unpackedSize=267000000))


def codex():
    return dict(name="@openai/codex", version="0.175.1", optionalDependencies={
        "@openai/codex-linux-arm64": "npm:@openai/codex@0.175.1-linux-arm64"})


def freebuff():
    return dict(name="freebuff", version="0.2.39", cpu=["x64", "arm64"], os=["darwin", "linux", "win32"],
                binaryChecksums={"linux-arm64": "AB" * 32, "linux-x64": "cd" * 32},
                dist=dict(integrity=SRI, unpackedSize=12000))


class Sources(unittest.TestCase):
    def test_linux_glibc_packages(self):
        for app, package, path in (("claude", "@anthropic-ai/claude-code-linux-arm64", "package/claude"),
                                   ("opencode", "@opencode/cli-linux-arm64", "package/bin/opencode")):
            doc = native(package)
            fetch = Mock(return_value=doc)
            self.assertEqual(resolve(app, fetch), dict(version="2.1.358", executable=path,
                             url=doc["dist"]["tarball"], digest=HASH.hex(), unpacked_size=267000000))
            fetch.assert_called_once_with(f"{REGISTRY}/{package}/latest")

    def test_codex_resolves_platform_version_of_same_package(self):
        fetch = Mock(side_effect=[codex(), native("@openai/codex", "0.175.1-linux-arm64")])
        self.assertEqual(resolve("codex", fetch), dict(
            version="0.175.1", executable="package/vendor/aarch64-unknown-linux-musl/bin/codex",
            url=f"{REGISTRY}/@openai/codex/-/codex-0.175.1-linux-arm64.tgz",
            digest=HASH.hex(), unpacked_size=267000000))
        self.assertEqual(fetch.call_args_list, [call(f"{REGISTRY}/@openai/codex/latest"),
                                                call(f"{REGISTRY}/@openai/codex/0.175.1-linux-arm64")])

    def test_codex_rejects_mismatched_versions_and_aliases(self):
        with self.assertRaises(ValueError):
            resolve("codex", Mock(side_effect=[codex(), native("@openai/codex", "0.175.2-linux-arm64")]))
        doc = codex()
        doc["optionalDependencies"]["@openai/codex-linux-arm64"] = "npm:@other/codex@0.175.1-linux-arm64"
        fetch = Mock(return_value=doc)
        with self.assertRaises(ValueError):
            resolve("codex", fetch)
        fetch.assert_called_once()

    def test_freebuff_uses_binary_archive_checksum_and_not_wrapper(self):
        fetch = Mock(return_value=freebuff())
        self.assertEqual(resolve("freebuff", fetch), dict(
            version="0.2.39", executable="freebuff", digest="ab" * 32,
            url="https://codebuff.com/api/releases/download/0.2.39/freebuff-linux-arm64.tar.gz"))
        fetch.assert_called_once_with(f"{REGISTRY}/freebuff/latest")
        for sums in (None, {}, {"linux-x64": "cc" * 32}, {"linux-arm64": "g" * 64}):
            with self.assertRaises(ValueError):
                resolve("freebuff", Mock(return_value=dict(freebuff(), binaryChecksums=sums)))

    def test_allowlist_before_requests_and_stable_versions_only(self):
        fetch = Mock()
        with self.assertRaises(ValueError):
            resolve("other", fetch)
        fetch.assert_not_called()
        for version in (None, 2, "1.2.3-beta.1", "1.2.3/../other", "1.2.3?q", "1.2.3\n", "00.2.3"):
            with self.assertRaises(ValueError):
                resolve("freebuff", Mock(return_value=dict(freebuff(), version=version)))

    def test_reject_malformed_and_substituted_metadata(self):
        doc = native("@opencode/cli-linux-arm64")
        for invalid in (None, [], dict(doc, name="untrusted"), dict(doc, cpu=["x64"]),
                        dict(doc, os=["android"]), dict(doc, dist=None)):
            with self.assertRaises(ValueError):
                resolve("opencode", Mock(return_value=invalid))
        for url in ("https://registry.npmjs.org.other.invalid/archive", "http://registry.npmjs.org",
                    doc["dist"]["tarball"].replace("arm64", "x64")):
            with self.assertRaises(ValueError):
                resolve("opencode", Mock(return_value=dict(doc, dist=dict(doc["dist"], tarball=url))))
        for value in (None, SRI[:-4], "sha1-AAAA", SRI + " extra", SRI.replace("sha512-", "sha512-!")):
            with self.assertRaises(ValueError):
                resolve("opencode", Mock(return_value=dict(doc, dist=dict(doc["dist"], integrity=value))))


if __name__ == "__main__":
    unittest.main()
