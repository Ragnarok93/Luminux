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


def agy():
    return dict(version="1.6.6", sha512=HASH.hex(),
                url="https://storage.googleapis.com/antigravity-public/antigravity-cli/"
                    "1.6.6-5246849309868032/linux-arm/cli_linux_arm64.tar.gz")


def opencode_desktop():
    name = "opencode-desktop-linux-arm64.deb"
    asset = dict(name=name, digest="sha256:" + "ab" * 32, size=143000000, state="uploaded",
                 browser_download_url="https://github.com/anomalyco/opencode/releases/download/v2.7.0/" + name)
    return dict(tag_name="v2.7.0", assets=[asset], draft=False, prerelease=False)


class Sources(unittest.TestCase):
    def test_google_antigravity_linux_arm64(self):
        doc = agy()
        fetch = Mock(return_value=doc)
        self.assertEqual(resolve("agy", fetch), dict(version="1.6.6", executable="antigravity",
                                                     url=doc["url"], digest=HASH.hex()))
        fetch.assert_called_once_with("https://antigravity-cli-auto-updater-974169037036.us-central1.run.app"
                                      "/manifests/linux_arm64.json")

    def test_antigravity_rejects_wrong_release_platform_and_digest(self):
        doc = agy()
        url = doc["url"]
        for change in (dict(version="1.6.7"), dict(url=None), dict(url=url + "?version=latest"),
                       dict(url=url.replace("antigravity-public", "other-bucket")),
                       dict(url=url.replace("linux-arm/", "linux-x64/")),
                       dict(url=url.replace("arm64.tar.gz", "x64.tar.gz")),
                       dict(url=url.replace("5246849309868032", "../unverified")),
                       dict(version="1.6.6-rc", url=url.replace("1.6.6", "1.6.6-rc")),
                       dict(sha512=None), dict(sha512="ab" * 32), dict(sha512="x" * 128)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve("agy", Mock(return_value=dict(doc, **change)))

    def test_opencode_desktop_selects_only_the_stable_deb(self):
        doc = opencode_desktop()
        asset = doc["assets"][0]
        doc["assets"].insert(0, dict(asset, name="opencode-desktop-linux-arm64.AppImage"))
        fetch = Mock(return_value=doc)
        self.assertEqual(resolve("opencode-desktop", fetch), dict(version="2.7.0", executable="usr/bin/opencode",
                         format="deb", digest="ab" * 32, size=asset["size"], url=asset["browser_download_url"]))
        fetch.assert_called_once_with("https://api.github.com/repos/anomalyco/opencode/releases/latest")

    def test_opencode_desktop_rejects_invalid_release_and_asset_metadata(self):
        doc = opencode_desktop()
        asset = doc["assets"][0]
        for change in (dict(prerelease=True), dict(draft=True), dict(tag_name="v2.7.0-beta"),
                       dict(tag_name="v2.7.1"), dict(assets=None), dict(assets=[asset, asset])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve("opencode-desktop", Mock(return_value=dict(doc, **change)))
        for change in (dict(name="opencode-desktop-linux-amd64.deb"), dict(state="new"), dict(size=True),
                       dict(size=0), dict(size=1 << 32), dict(digest=None), dict(digest="sha256:ab"),
                       dict(browser_download_url=asset["browser_download_url"].replace("anomalyco", "other"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve("opencode-desktop", Mock(return_value=dict(doc, assets=[dict(asset, **change)])))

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
