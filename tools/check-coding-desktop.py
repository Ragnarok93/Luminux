#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ARM64 desktop repository and private Debian extraction regression fixtures."""
import base64
import io
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
import coding_desktop as desktop
from coding_tools import Problem

OPENAI = "https://persistent.oaistatic.com/codex-app-prod/linux/deb/"
CLAUDE = "https://downloads.claude.ai/claude-desktop/apt/stable/"
GOOGLE = "https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev/"
ELF = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(44)


def stanza(version="20.10192.1", google=False):
    package = "antigravity-app" if google else "claude-desktop"
    filename = (f"pool/antigravity-app-debian/antigravity-app_{version}_arm64_0d8e1188f67e7b2625536e0b266f58b5.deb"
                if google else f"pool/main/c/claude-desktop/claude-desktop_{version}_arm64.deb")
    return (f"Package: {package}\nArchitecture: arm64\nVersion: {version}\n"
            "Description: Desktop application\n Filename: not-a-field\n"
            f"Filename: {filename}\nSize: 190068276\nInstalled-Size: 687456\nSHA256: {'ab' * 32}\n\n")


def index(text):
    return Mock(return_value=io.BytesIO(text.encode()))


class Repositories(unittest.TestCase):
    def test_freebuff_takes_only_matching_official_arm64_deb_metadata(self):
        filename = "Freebuff-0.0.213-linux-arm64.deb"
        digest = base64.b64encode(bytes(range(64))).decode()
        data = (f"version: 0.0.213\nfiles:\n  - url: {filename}\n    sha512: {digest}\n    size: 161859956\n"
                f"path: {filename}\nsha512: {digest}\nreleaseNotes: |\n  New features\n")
        fetch = index(data)
        result = desktop.resolve("freebuff-desktop", fetch)
        fetch.assert_called_once_with("https://freebuff.com/api/desktop/updates/linux-arm64-deb/latest-linux-arm64.yml")
        self.assertEqual(result, dict(version="0.0.213", digest=bytes(range(64)).hex(), size=161859956,
                         executable="opt/Freebuff/freebuff", format="deb",
                         url="https://github.com/CodebuffAI/codebuff-community/releases/download/"
                             "freebuff-desktop-v0.0.213/" + filename))
        for old, new in (("arm64", "x86_64"), (".deb", ".AppImage"), ("version: 0.0.213", "version: 0.0.214"),
                         (filename, "../" + filename), ("path: F", "path: X"), ("161859956", "0"),
                         ("161859956", "671088641"), (digest, digest[:-4]), (digest, "!" * len(digest)),
                         ("files:", "files: []"), ("files:", "version: 1.2.3\nfiles:")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                desktop.resolve("freebuff-desktop", index(data.replace(old, new)))
        for invalid in (data.replace(digest, "A" * 86 + "==", 1), data + " " * 65536, ""):
            with self.assertRaises(ValueError):
                desktop.resolve("freebuff-desktop", index(invalid))

    def test_chatgpt_uses_the_versioned_arm64_package_and_checksum(self):
        doc = stanza("26.1215.41732").replace("claude-desktop", "chatgpt")
        fetch = index(stanza() + doc + doc.replace("arm64", "amd64"))
        result = desktop.resolve("chatgpt", fetch)
        feed = OPENAI + "dists/stable/main/binary-arm64/Packages"
        url = OPENAI + "pool/main/c/chatgpt/chatgpt_26.1215.41732_arm64.deb"
        fetch.assert_called_once_with(feed)
        self.assertEqual(result["url"], url)
        self.assertEqual(result["digest"], "ab" * 32)
        self.assertEqual(result["executable"], "usr/lib/chatgpt/ChatGPT")
        self.assertTrue(desktop.valid_url(feed) and desktop.valid_url(url))
        for item in (url.replace("arm64", "amd64"), OPENAI + "latest/chatgpt_arm64.deb",
                     url.replace("pool/", "../pool/"), url.replace("chatgpt/", "codex/"),
                     feed.replace("arm64", "amd64"), feed.replace(".com/", ".com.invalid/")):
            self.assertFalse(desktop.valid_url(item))
        for invalid in (doc.replace("_arm64.deb", "_amd64.deb"), doc.replace("SHA256:", "SHA1:"),
                        doc.replace("_26.1215.", "_26.1201."), doc.replace("Package: chatgpt", "Package: codex")):
            with self.assertRaises(ValueError):
                desktop.resolve("chatgpt", index(invalid))

    def test_latest_arm64_by_numeric_version(self):
        fetch = index(stanza("9.12.1") + stanza() + stanza("20.10192.2-rc") + stanza("20.999.2"))
        result = desktop.resolve("claude-desktop", fetch)
        fetch.assert_called_once_with(CLAUDE + "dists/stable/main/binary-arm64/Packages")
        self.assertEqual(result, dict(
            version="20.10192.1", size=190068276, unpacked_size=687456 * 1024, digest="ab" * 32,
            executable="usr/lib/claude-desktop/claude-desktop", format="deb",
            url=CLAUDE + "pool/main/c/claude-desktop/claude-desktop_20.10192.1_arm64.deb"))
        self.assertTrue(desktop.valid_url(result["url"]))

    def test_google_app_repository_only(self):
        fetch = index(stanza("2.43.1", google=True) + stanza())
        result = desktop.resolve("antigravity", fetch)
        feed = GOOGLE + "dists/antigravity-app-debian/main/binary-arm64/Packages"
        fetch.assert_called_once_with(feed)
        url = GOOGLE + "pool/antigravity-app-debian/antigravity-app_2.43.1_arm64_0d8e1188f67e7b2625536e0b266f58b5.deb"
        self.assertEqual(result["url"], url)
        self.assertEqual(result["executable"], "opt/Antigravity/antigravity-app")
        self.assertTrue(desktop.valid_url(feed) and desktop.valid_url(url))
        for item in (url.replace("arm64", "amd64"), url + "?payload", url.replace("pool/", "../pool/"),
                     url.replace("https:", "http:"), feed.replace(".dev/", ".dev.invalid/"),
                     feed.replace("antigravity-app-debian", "antigravity-debian")):
            self.assertFalse(desktop.valid_url(item))
        for data in (stanza(), stanza("2.43.1", True).replace("0d8e", "abcd9")):
            with self.assertRaises(ValueError):
                desktop.resolve("antigravity", index(data))

    def test_reject_substitution_and_no_downgrade(self):
        original = stanza()
        for old, new in (("SHA256: ab", "SHA256: zz"), ("SHA256: ", "SHA256: 00\nSHA256: "),
                         ("Size: 190068276", "Size: 671088641"), ("687456", "0"), ("687456", "2097153"),
                         ("pool/", "pool/../"), ("_arm64.deb", "_amd64.deb"), ("_20.10192.1", "_19.0.0")):
            with self.subTest(field=old), self.assertRaises(ValueError):
                desktop.resolve("claude-desktop", index(stanza("1.1.1") + original.replace(old, new)))
        for doc in (original * 2, original.replace("Architecture: arm64", "Architecture: amd64"),
                    stanza("1.0.0-beta"), "x" * (desktop.INDEX_LIMIT + 1)):
            with self.assertRaises(ValueError):
                desktop.resolve("claude-desktop", index(doc))
        fetch = Mock()
        with self.assertRaises(ValueError):
            desktop.resolve("other", fetch)
        fetch.assert_not_called()


class Packages(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.stage = self.root / "stage"
        self.stage.mkdir()

    def package(self, key, omit=None):
        tree = self.root / key

        def put(name, body, mode=0o644):
            if name != omit:
                path = tree / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body)
                path.chmod(mode)

        control = (f"Package: {desktop.PACKAGES[key]}\nVersion: 1.2.3\nArchitecture: arm64\n"
                   "Maintainer: Test <test@example.org>\nDescription: Test package\n")
        put("DEBIAN/control", control.encode())
        (tree / "DEBIAN").chmod(0o755)
        put("DEBIAN/postinst", f"#!/bin/sh\ntouch '{self.root}/ran-script'\n".encode(), 0o755)
        put("etc/apt/sources.list.d/ignored.list", b"ignored")
        put("usr/share/applications/ignored.desktop", b"ignored")
        (tree / "usr/unused").symlink_to("/outside")
        exe = desktop.EXECUTABLES[key]
        put(exe, ELF, 0o4755)
        if key == "opencode-desktop":
            put("usr/share/opencode/opencode-cli", ELF, 0o755)
            put("usr/share/opencode/i18n/en.txt", b"labels")
            put("usr/share/opencode/apparmor-profile", b"ignored")
        else:
            app = str(Path(exe).parent)
            put(app + "/chrome-sandbox", ELF, 0o4755)
            put(app + "/resources/app.asar", b"application data")
            if key == "antigravity":
                put(app + "/resources/bin/language_server", ELF, 0o755)
            elif key == "freebuff-desktop":
                put(app + "/resources/bun/bun", ELF, 0o755)
                put(app + "/resources/git/bin/git", ELF, 0o755)
                put(str(desktop.FREEBUFF_GIT / "git"), ELF, 0o755)
                put(str(desktop.FREEBUFF_GIT / "git-remote-http"), ELF, 0o755)
                (tree / desktop.FREEBUFF_GIT / "git-fsck").symlink_to("git")
                (tree / desktop.FREEBUFF_GIT / "git-remote-https").symlink_to("git-remote-http")
            elif key == "chatgpt":
                put(app + "/resources/codex", ELF, 0o755)
                put("usr/lib/chatgpt-backup/other", b"ignored")
                (tree / "usr/bin").mkdir()
                (tree / "usr/bin/chatgpt").symlink_to("../lib/chatgpt/codex-launcher")
        deb = self.root / f"{key}.deb"
        subprocess.run(["dpkg-deb", "--build", tree, deb], check=True, stdout=subprocess.DEVNULL)
        return deb, dict(version="1.2.3", executable=exe, size=deb.stat().st_size, format="deb")

    def test_real_deb_payload_without_maintainer_scripts_or_privileges(self):
        for key in ("chatgpt", "claude-desktop", "antigravity", "opencode-desktop"):
            with self.subTest(key=key):
                deb, info = self.package(key)
                dest = self.stage / key
                dest.mkdir()
                exe = desktop.extract(key, deb, dest, info)
                self.assertEqual(exe, info["executable"])
                self.assertEqual(stat.S_IMODE((dest / exe).stat().st_mode), 0o700)
                self.assertFalse((self.root / "ran-script").exists())
                self.assertFalse((dest / "etc").exists())
                self.assertFalse(any(f.is_symlink() or f.name in {"chrome-sandbox", "apparmor-profile", "ignored.desktop"}
                                     for f in dest.rglob("*")))
                if key == "opencode-desktop":
                    self.assertEqual((dest / "usr/share/opencode/i18n/en.txt").read_bytes(), b"labels")
                elif key == "chatgpt":
                    self.assertEqual((dest / "usr/lib/chatgpt/resources/codex").read_bytes(), ELF)
                    self.assertFalse((dest / "usr/lib/chatgpt-backup").exists())
                    self.assertFalse((dest / "usr/bin").exists())

    def test_freebuff_preserves_only_local_git_aliases(self):
        deb, info = self.package("freebuff-desktop")
        self.assertEqual(desktop.extract("freebuff-desktop", deb, self.stage, info), "opt/Freebuff/freebuff")
        core = self.stage / desktop.FREEBUFF_GIT
        self.assertTrue((core / "git-fsck").samefile(core / "git"))
        self.assertTrue((core / "git-remote-https").samefile(core / "git-remote-http"))
        self.assertFalse((self.stage / "opt/Freebuff/chrome-sandbox").exists())
        self.assertFalse((self.root / "ran-script").exists())
        self.assertFalse((self.stage / "usr").exists())

    def test_freebuff_rejects_unsafe_aliases_and_missing_helpers(self):
        for link, target in (("git-exec", "../git"), ("git-exec", "/usr/bin/git"),
                             ("git-exec", "git-fetch"), ("other", "git"), ("../git-fetch", "git")):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as archive:
                item = tarfile.TarInfo(str(desktop.FREEBUFF_GIT / link))
                item.type, item.linkname = tarfile.SYMTYPE, target
                archive.addfile(item)
            stream.seek(0)
            with self.subTest(target=target), self.assertRaises(ValueError):
                desktop._unpack("freebuff-desktop", stream, self.stage)
        deb, info = self.package("freebuff-desktop", omit="opt/Freebuff/resources/bun/bun")
        with self.assertRaises((OSError, Problem)):
            desktop.extract("freebuff-desktop", deb, self.stage, info)

    def test_chatgpt_requires_its_bundled_helper(self):
        deb, info = self.package("chatgpt", omit="usr/lib/chatgpt/resources/codex")
        with self.assertRaises((OSError, Problem)):
            desktop.extract("chatgpt", deb, self.stage, info)

    def test_mismatched_release_and_missing_approved_helper(self):
        deb, info = self.package("opencode-desktop", omit="usr/share/opencode/opencode-cli")
        for change in (dict(version="2.0.0"), dict(executable="usr/bin/foo"), dict(size=1)):
            with self.assertRaises(ValueError):
                desktop.extract("opencode-desktop", deb, self.stage, dict(info, **change))
            self.assertEqual(list(self.stage.iterdir()), [])
        with self.assertRaises((OSError, Problem)):
            desktop.extract("opencode-desktop", deb, self.stage, info)

    def test_unsafe_members(self):
        for name, kind in (("/tmp/file", tarfile.REGTYPE), ("opt/Antigravity/../../escape", tarfile.REGTYPE),
                           ("opt/Antigravity/link", tarfile.SYMTYPE), ("opt/Antigravity/hardlink", tarfile.LNKTYPE),
                           ("opt/Antigravity/pipe", tarfile.FIFOTYPE)):
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as tar:
                item = tarfile.TarInfo(name)
                item.type = kind
                item.linkname = "/outside"
                tar.addfile(item)
            archive.seek(0)
            with self.subTest(name=name), self.assertRaises(ValueError):
                desktop._unpack("antigravity", archive, self.stage)
            self.assertEqual(list(self.stage.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
