"""Reproduce Android's extraction timestamps using the signed Debian catalog image."""
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit


class Mirror(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path not in releases:
            self.send_error(404)
            return
        # A client claiming to have just downloaded the release gets a hit.
        # Even on a full fetch, serve the real *expired* signed bytes first.
        since = self.headers.get("If-Modified-Since")
        hit = since and parsedate_to_datetime(since).timestamp() >= modified
        replies[path] = 304 if hit else 200
        self.send_response(replies[path])
        self.send_header("Last-Modified", formatdate(modified, usegmt=True))
        if not hit:
            self.send_header("Content-Length", str(len(releases[path])))
        self.end_headers()
        if not hit:
            self.wfile.write(releases[path])


with tempfile.TemporaryDirectory() as work:
    guest = Path(work) / "root"
    shutil.copytree("/tmp/guest", guest, symlinks=True)
    stage = Path(work) / "stage"
    stage.mkdir()
    command = ["proot/src/proot", "--kill-on-exit", "-r", guest, "-w", "/", "-0",
               "-b", f"{stage}:/tmp"]
    for mount in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
        command.extend(["-b", "/" + mount])
    command.extend(["/usr/bin/env", "-i", "PATH=/usr/bin:/bin:/usr/sbin:/sbin", "LANG=C.UTF-8",
                    "HOME=/root", "/bin/sh", "-ec"])
    refresh = Path("tools/apt.sh").read_text() + "\nrefresh_apt\n"
    lists = guest / "var/lib/apt/lists"
    sources = guest / "etc/apt/sources.list.d/debian.sources"
    # Isolate the two affected suites, keeping the image's Signed-By keyring.
    sources.write_text(sources.read_text().replace("Suites: trixie trixie-updates", "Suites: trixie-updates"))
    files = {f"/{repo}/dists/{suite}/InRelease": lists / f"deb.debian.org_{repo}_dists_{suite}_InRelease"
             for repo, suite in (("debian", "trixie-updates"), ("debian-security", "trixie-security"))}
    releases = {path: file.read_bytes() for path, file in files.items()}
    modified = time.time() - 3600
    with ThreadingHTTPServer(("127.0.0.1", 0), Mirror) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proxy = f"export http_proxy=http://127.0.0.1:{server.server_port}/\n"
        for script, expected in (("apt-get -o APT::Update::Error-Mode=any update", 304), (refresh, 200)):
            replies = {}
            for file in files.values():
                file.touch()
            result = subprocess.run([*command, proxy + script], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, timeout=60)
            print(result.stdout)
            assert replies == dict.fromkeys(files, expected), replies
            assert result.returncode == 100
            assert all(f"{path} is expired" in result.stdout for path in files)
            assert all(file.read_bytes() == releases[path] for path, file in files.items())
        server.shutdown()

    # A working mirror must recover the same installation with no cache deletion.
    for file in files.values():
        file.touch()
    subprocess.run([*command, refresh], check=True, timeout=180)
    assert all(file.read_bytes() != releases[path] for path, file in files.items())
    print("Verified stale hits, rejection of expired downloads and signed refresh of both suites.")
