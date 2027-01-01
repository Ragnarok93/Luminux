#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install a matching unofficial editor as the desktop user, never as APT.

Only an authenticated catalog may select an executable. The publisher
installation stays in charge of documents, dependencies and updates.
"""
import base64
import contextlib
import fcntl
import functools
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
RELEASES = runpy.run_path(str(HERE / "artcraft.py"))["RELEASES"]
ROOT = Path.home() / ".local/share/luminux/artcraft"
BIN = Path("/usr/bin")
CATALOG_URL = "https://github.com/Ragnarok93/Luminux/releases/download/artcraft-v1/catalog.json"
ASSETS = "https://github.com/Ragnarok93/Luminux/releases/download/"
DOMAIN = b"Luminux Cutefish editor catalog v1\n"
MAX_CATALOG = 512 * 1024
MAX_EDITOR = 2**31
HASH = re.compile("[0-9a-f]{64}")
PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MIICIjANBgkqhkiG9w0BAQEFAAOCAg8AMIICCgKCAgEAw7O8KSIL1xSPr6hhrnZM
RLDd69ZfvaP4pdso/sE9Rt6EBKlp0SMhKjnCNCTGNC5s2v58myixTFmf9crKAVkK
v+pY9d4t3xmZqQy2BA43d2DDDbwh8yZ/u3kYNmR7L3ac3+lQc/SkKJY5UspxHS0n
DKPH9ZeXC9qK8qoG+y+XVwXlITU/5A1bb49HCMhzO6J0CflPieR3v9VNwIKGGmZI
nkpIazx+iUQZN/YETYu4miBn8vjXCAl6jziZQmzNv93+K+jlecwMTz57WQulDmmc
w5k3pn8ECt29NrrQN71v9NgVvQwxCOXtpGXuQ1Tgbrabf+mdeFIR8UgnoasAV985
NWuRjIpu9fgq78vv9H3VL4/bLECdVAgDe4J6rfAKmIdbnnqH5gxFsdGSn0O7lAON
QdBTrII0Q3UI6ZwWRydAXDENblZCp0ToYmu7Smvu6iWJ0i5Sit/RUd2wKNJbaL3O
HN/MUd3Tqro/Xus+bJ0NOovt6NCVjL8SjpnPIgDIMthc0qoXUt5PSlKoZt3L/Szp
9iVhoYetfQDKaFfDPuEfvZzrnrAKpyJJ+pTbSC5fO5/P1kqj1SHj8Y3l78P/V9NH
pcxPvGKQFXjNfrE2uF5hzNKkWhztbfuUan7vAD/+ic479JxgVWhUqYpUOwMWlqu/
xa5Ijl12ZQ0nh2DCQMRM31cCAwEAAQ==
-----END PUBLIC KEY-----
"""
ERRORS = (OSError, ValueError, TypeError, KeyError, EOFError, tarfile.TarError,
          subprocess.SubprocessError, http.client.HTTPException, RecursionError)


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, url):
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.netloc not in
                ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")):
            raise ValueError("Untrusted redirect")
        return super().redirect_request(req, fp, code, msg, headers, url)


def get(url):
    return urllib.request.build_opener(Redirect()).open(url, timeout=25)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def atomic(path, data):
    if not isinstance(data, bytes):
        data = json.dumps(data, sort_keys=True).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_CATALOG:
        raise ValueError("Invalid metadata")
    return path.read_bytes()


def verify(raw):
    if len(raw) > MAX_CATALOG:
        raise ValueError("Oversized catalog")
    envelope = json.loads(raw)
    body = base64.b64decode(envelope["payload"], validate=True)
    signature = base64.b64decode(envelope["signature"], validate=True)
    with tempfile.TemporaryDirectory() as work:
        pub, sig = Path(work) / "pub", Path(work) / "sig"
        pub.write_bytes(PUBLIC_KEY)
        sig.write_bytes(signature)
        subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-verify", pub, "-signature", sig],
                       input=DOMAIN + body, check=True, capture_output=True, timeout=10,
                       env={"PATH": "/usr/bin:/bin", "OPENSSL_CONF": "/dev/null"})
    catalog = json.loads(body)
    if (catalog["schema"] != 1 or type(catalog["generation"]) is not int
            or catalog["generation"] < 1 or not isinstance(catalog["editors"], list)):
        raise ValueError("Invalid catalog")
    return catalog


@functools.cache
def policy():
    # Cache only the module. Reread preferences on every check so disabling
    # an editor during a long download takes effect before activation.
    return runpy.run_path(str(HERE / "menu_integration.py"))["preferences"]


def allowed(key):
    if os.environ.get("LUMINUX_CATALOG_INSTALL") != "1":
        return False
    pref = policy()()
    return pref["automatic"] and f"ai.storyteller.{key}.desktop" not in pref["disabled"]


def installed(key):
    if key not in RELEASES or not (BIN / key).is_file() or (BIN / key).is_symlink():
        return None
    # A local .deb with the exact verified publisher executable can use
    # the same menu client. Only APT decides who owns upgrades and removal.
    state = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${db:Status-Status} ${Architecture} ${Version}", key + ":arm64"],
        text=True, timeout=5, stderr=subprocess.DEVNULL)
    match = re.fullmatch(r"installed arm64 (\d+\.\d+\.\d+-[0-9]+)", state)
    return match[1] if match else None


def fingerprint(key):
    info = (BIN / key).stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def match(catalog, key, version, publisher):
    # Prefer the exact release. A repackaging can change version and .deb
    # digest without changing a single executable byte. Never use a version
    # range or an app name alone to infer compatibility.
    candidates = [row for row in catalog["editors"] if row["key"] == key and row["publisher"] == publisher]
    for row in sorted(candidates, key=lambda item: item["version"] != version):
        if not re.fullmatch(r"\d+\.\d+\.\d+-[0-9]+", row["version"]):
            continue
        if (row["protocol"] != "cutefish-main-menu-v1"
                or not all(HASH.fullmatch(row[f]) for f in ("editor", "archive", "publisher"))
                or type(row["size"]) is not int or not 64 <= row["size"] <= MAX_EDITOR
                or type(row["packed"]) is not int or not 64 <= row["packed"] <= MAX_EDITOR
                or not re.fullmatch(r"(?:editors-[a-z0-9.-]+/)?[a-z0-9.-]+\.gz", row["asset"])):
            raise ValueError("Invalid build row")
        return row
    return None


def supported(key):
    if key not in ("effectcraft", "lightcraft"):
        return True
    # Linux AArch64 HWCAP_FPHP and HWCAP_ASIMDHP are required by gemm-f16.
    import ctypes
    getauxval = ctypes.CDLL(None).getauxval
    getauxval.restype = ctypes.c_ulong
    return getauxval(16) & 0x600 == 0x600


def safe(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022


def choose(key):
    """No network or installation work in the foreground launcher."""
    directory = ROOT / key
    active = directory / "active.json"
    if key not in RELEASES or not active.is_file() or not supported(key) or not allowed(key):
        return None
    version = installed(key)
    if not version or not safe(ROOT, True) or not safe(directory, True) or not safe(active):
        return None
    # Never trust a user-writable receipt alone, including in an Android-owned guest.
    catalog = verify(read(ROOT / "catalog.json"))
    state = json.loads(read(active))
    stamp = fingerprint(key)
    if state["version"] != version:
        return None
    row = match(catalog, key, version, digest(BIN / key))
    if not row or row["editor"] != state["editor"]:
        return None
    folder = directory / row["editor"]
    file = folder / key
    if (not safe(folder, True) or not safe(file) or not os.access(file, os.X_OK)
            or file.stat().st_size != row["size"] or digest(file) != row["editor"]
            or stamp != fingerprint(key)):
        return None
    return str(file)


def report(folder, text, loading=False):
    atomic(folder / "progress.json", {"message": text, "time": int(time.time()), "loading": loading})


def fetch(folder, key, row):
    target = folder / row["editor"]
    editor = target / key
    if (target.exists() and safe(target, True) and editor.exists() and safe(editor)
            and os.access(editor, os.X_OK) and digest(editor) == row["editor"]):
        return
    if shutil.disk_usage(folder).free < row["size"] + row["packed"] + 384 * 1024**2:
        raise OSError(28, "Insufficient space")
    with tempfile.TemporaryDirectory(dir=folder, prefix=".stage-") as stage:
        pack = Path(stage) / "download"
        data = hashlib.sha256()
        size, last = 0, -1
        end = time.monotonic() + 1800
        with get(ASSETS + row["asset"]) as stream, pack.open("xb") as output:
            while block := stream.read(1024 * 1024):
                size += len(block)
                if size > row["packed"] or time.monotonic() > end:
                    raise ValueError("Unexpected download length")
                output.write(block)
                data.update(block)
                step = size * 20 // row["packed"]
                if step != last:
                    if not allowed(key):
                        raise ValueError("Disabled")
                    report(folder, f"Downloading the Luminux editor · {step*5}%", True)
                    last = step
        if size != row["packed"] or data.hexdigest() != row["archive"]:
            raise ValueError("Bad archive")
        # Extract only three bounded regular files. Ignore all tar ownership,
        # modes and timestamps. No archive-supplied path is ever resolved.
        names = {key: row["size"], "NOTICE.txt": 64 << 20, "inventory.json": 8 << 20}
        with tarfile.open(pack, "r|gz") as archive:
            for member in archive:
                if (member.name not in names or not member.isreg() or member.sparse
                        or not 0 < member.size <= names.pop(member.name)):
                    raise ValueError("Unexpected component")
                with archive.extractfile(member) as src, (Path(stage) / member.name).open("xb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
        pack.unlink()
        file = Path(stage) / key
        if names or file.stat().st_size != row["size"] or digest(file) != row["editor"]:
            raise ValueError("Bad editor")
        with file.open("rb") as binary:
            header = binary.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:] != b"\xb7\x00":
            raise ValueError("Wrong architecture")
        file.chmod(0o700)
        if target.exists():
            if not safe(target, True):
                raise ValueError("Unsafe destination")
            shutil.rmtree(target)
        os.rename(stage, target)


def cleanup(folder, keep=None):
    if not folder.is_dir() or not safe(folder, True):
        return
    for child in folder.iterdir():
        if child.name != keep and (HASH.fullmatch(child.name) or child.name.startswith(".stage-")):
            if safe(child, True):
                shutil.rmtree(child)
    if keep is None:
        for child in ("active.json", "progress.json"):
            (folder / child).unlink(missing_ok=True)


def catalog(refresh):
    path = ROOT / "catalog.json"
    old = None
    with contextlib.suppress(*ERRORS):
        old = verify(read(path))
        if not refresh and time.time() - path.stat().st_mtime < 21600:
            return old
    try:
        with get(CATALOG_URL) as response:
            raw = response.read(MAX_CATALOG + 1)
        new = verify(raw)
        if old and new["generation"] < old["generation"]:
            raise ValueError("Outdated index")
        atomic(path, raw)
        return new
    except ERRORS:
        if old:
            return old
        raise


def sync(refresh=False, retry=None):
    ROOT.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not safe(ROOT, True):
        return
    with os.fdopen(os.open(ROOT / "lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w") as lock:
        # Coalesce concurrent Store, package and desktop notifications. A
        # second pass picks up installs completed during a long download.
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            atomic(ROOT / "again", b"")
            return
        while True:
            (ROOT / "again").unlink(missing_ok=True)
            reconcile(refresh, retry)
            if not (ROOT / "again").exists():
                break
            # A queued notification does not invalidate a freshly verified index.
            refresh = False


def reconcile(refresh, retry=None):
    index = None
    unavailable = False
    for key in RELEASES:
        folder = ROOT / key
        try:
            version = installed(key)
            if not version:
                cleanup(folder)
                continue
            if not allowed(key):
                if folder.is_dir() and safe(folder, True):
                    (folder / "progress.json").unlink(missing_ok=True)
                continue
            folder.mkdir(mode=0o700, exist_ok=True)
            if not safe(folder, True):
                continue
            if not supported(key):
                report(folder, "This editor needs ARM half-precision instructions. Using publisher menus.")
                continue
            stamp = fingerprint(key)
            active = folder / "active.json"
            if index is None:
                if unavailable:
                    raise OSError("Catalog unavailable")
                try:
                    index = catalog(refresh)
                except ERRORS:
                    unavailable = True
                    raise
            if not refresh and key != retry and active.exists():
                with contextlib.suppress(*ERRORS):
                    state = json.loads(read(active))
                    if (state["version"] == version and state["fingerprint"] == stamp
                            and state["generation"] == index["generation"]
                            and HASH.fullmatch(state["editor"])
                            and (folder / "progress.json").is_file()
                            and (folder / state["editor"] / key).is_file()):
                        continue
            row = match(index, key, version, digest(BIN / key))
            if row is None:
                cleanup(folder)
                report(folder, f"No verified Luminux editor for {version}. Using publisher menus.")
                continue
            report(folder, "Preparing the matching Luminux editor.", True)
            fetch(folder, key, row)
            if installed(key) != version or fingerprint(key) != stamp or not allowed(key):
                (folder / "progress.json").unlink(missing_ok=True)
                continue
            atomic(active, dict(editor=row["editor"], generation=index["generation"],
                                version=version, fingerprint=stamp))
            cleanup(folder, row["editor"])
            report(folder, "Luminux editor ready. Reopen to use the desktop menu.")
        except ERRORS as exc:
            if folder.is_dir() and safe(folder, True):
                with contextlib.suppress(OSError):
                    reason = ("Storage full" if getattr(exc, "errno", None) == 28 else
                              "Download unavailable" if isinstance(exc, OSError) else "Verification failed")
                    report(folder, reason + ". Reapply in App Integration to retry.")


if __name__ == "__main__":
    if (os.geteuid() == 0 or os.getenv("WAYLAND_DISPLAY") != "cutefish-0"
            or os.environ.get("LUMINUX_CATALOG_INSTALL") != "1"):
        sys.exit(64)
    os.umask(0o077)
    requested = sys.argv[1] if len(sys.argv) == 2 and sys.argv[1] in RELEASES else None
    sync(sys.argv[1:] == ["--refresh"], requested)
