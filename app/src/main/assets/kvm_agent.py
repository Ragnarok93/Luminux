#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The unprivileged end of Luminux's private virtio port. No RPC shell."""
import http.server
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import select
import shlex
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit, quote

BROWSER = ["/usr/lib/chromium/chromium", "--ozone-platform=x11", "--disable-gpu",
           "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
           "--disable-breakpad", "--start-maximized", "--user-data-dir=/tmp/kvm-cache/browser"]
SYSTEM = os.getenv("LUMINUX_SYSTEM_GUEST") == "1"
INTEGRATED = os.getenv("LUMINUX_INTEGRATED") == "1"
WAYLAND = bool(os.getenv("WAYLAND_DISPLAY")) and (SYSTEM or INTEGRATED)
if SYSTEM or INTEGRATED:
    BROWSER = [opt for opt in BROWSER if not opt.startswith(("--ozone-platform=", "--user-data-dir=", "--start-maximized"))]
    BROWSER.extend(["--ozone-platform=" + ("wayland" if WAYLAND else "x11"), "--disable-background-mode",
                    "--user-data-dir=" + ("/var/lib/luminux/config/chromium" if SYSTEM else "/tmp/kvm-cache/browser")])
    if os.access("/dev/dri/renderD128", os.R_OK | os.W_OK):
        BROWSER.remove("--disable-gpu")
        BROWSER.append("--gpu-sandbox-failures-fatal")
    if not WAYLAND:
        BROWSER.append("--start-maximized")
DISPLAY_FLAGS = [opt for opt in BROWSER if opt.startswith(("--ozone-platform=", "--disable-gpu", "--start-maximized"))]
MAX = 32768
WELCOME = "data:text/html;charset=utf-8," + quote("""<!doctype html><html lang="en"><meta charset="utf-8">
<title>Luminux workspace</title>
<style>
:root{color-scheme:light dark}body{font:16px/1.55 'DejaVu Sans',sans-serif;margin:0;color:#1c2842;background:#f2f5fb}
main{margin:14vh auto;max-width:37em;padding:0 6vw}header{color:#325fd4;font-weight:bold}
h1{font-size:2rem;letter-spacing:-.04em;line-height:1.2;margin:.5em 0}p{max-width:34em}
aside{margin:2.5em 0;padding-left:1em;border-left:3px solid #8872d6}small{opacity:.8}
@media(prefers-color-scheme:dark){body{background:#161c2c;color:#e3e9fb}header{color:#8cabff}}
</style><main><header>Luminux &nbsp; / &nbsp; KVM</header><h1>Shared Home</h1>
<p>Use the address bar to browse, or start a sign-in from Cutefish. Keep the requesting app open.</p>
<aside>Open <b>Terminal</b> above for Git, Python, curl and ripgrep. Your files in <b>/home/luminux</b> are the same files you use in Cutefish. Save your work before stopping.</aside>
<small>Home changes persist. The browser profile is temporary. The clipboard stays separate.</small></main></html>""")


def isolated_renderer():
    # Require a real Chromium renderer in a nested PID namespace under seccomp.
    for pid in Path("/proc").glob("[0-9]*"):
        try:
            # A desktop Electron app may already have its own renderer.
            args = (pid / "cmdline").read_bytes().replace(b"\0", b" ").split()
            if not args or args[0] != os.fsencode(BROWSER[0]) or b"--type=renderer" not in args:
                continue
            status = dict(row.split(":", 1) for row in (pid / "status").read_text().splitlines() if ":" in row)
            if (status["Seccomp"].strip() == "2" and status["NoNewPrivs"].strip() == "1"
                    and len(status["NSpid"].split()) > 1):
                return True
        except (OSError, KeyError, UnicodeError):
            continue
    return False


class LocalReturn(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def do_GET(self):
        base = self.server.endpoint
        # Do not trust the browser to supply the callback authority.
        if (self.headers.get("Host") != urlsplit(base).netloc or len(self.path) > 16384
                or not self.path.isascii() or self.path.partition("?")[0] != urlsplit(base).path):
            self.send_error(404)
            return
        # Only the host can compare this request against the original pending grant.
        forwarded = self.server.handoff(self.path.partition("?")[2])
        message = (b"Sign-in delivered. You can close this tab." if forwarded else
                   b"Sign-in was not delivered. Start a new sign-in from your app.")
        self.send_response(200 if forwarded else 400)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(message)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(message)


class Returns:
    def __init__(self, endpoint, send):
        self.listeners = []
        self.result = threading.Event()
        self.submitted = threading.Event()
        self.success = False
        self.lock = threading.Lock()
        self.closed = False
        self.send = send
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1")
                or not parsed.port or parsed.port < 1024):
            raise ValueError()
        for ip in (["127.0.0.1", "::1"] if parsed.hostname == "localhost" else [parsed.hostname]):
            try:
                class Server(http.server.ThreadingHTTPServer):
                    address_family = socket.AF_INET6 if ipaddress.ip_address(ip).version == 6 else socket.AF_INET

                    def handle_error(self, request, address):
                        pass
                server = Server((ip, parsed.port), LocalReturn)
                server.endpoint = endpoint
                server.handoff = self.handoff
                self.listeners.append(server)
                threading.Thread(target=server.serve_forever, args=(.1,), daemon=True).start()
            except OSError:
                continue
        if not self.listeners:
            raise OSError()
        timer = threading.Timer(180, self.close)
        timer.daemon = True
        timer.start()

    def handoff(self, query):
        with self.lock:
            if self.closed or self.submitted.is_set() or not query:
                return False
            self.submitted.set()
            self.send(query)
        return self.result.wait(12) and self.success

    def close(self):
        with self.lock:
            self.closed = True
            for server in self.listeners:
                server.shutdown()
                server.server_close()
            self.listeners.clear()


def start_child(argv):
    child = subprocess.Popen(argv)
    threading.Thread(target=child.wait, daemon=True).start()


APPS = {"chatgpt": ("ChatGPT", "codex"), "claude-desktop": ("claude-desktop", "claude"),
        "freebuff-desktop": ("freebuff", ""), "antigravity": ("antigravity-app", "antigravity"),
        "codex": ("codex", ""), "codex-gui": ("codex", "")}


def register_browser():
    # The guest's desktop registrations and browser wrapper must never
    # overwrite Cutefish's defaults or executable files in shared Home.
    apps = Path(os.environ["XDG_DATA_HOME"])/"applications"
    apps.mkdir(parents=True, exist_ok=True)
    path = Path(os.environ["XDG_CONFIG_HOME"])/"mimeapps.list"
    path.parent.mkdir(exist_ok=True)
    defaults = ["[Default Applications]"]
    def add(name, command, schemes):
        handlers = ["x-scheme-handler/" + scheme for scheme in schemes]
        (apps / (name + ".desktop")).write_text(
            "[Desktop Entry]\nType=Application\nName=" + name + "\nExec=" + " ".join(command) +
            " %u\nMimeType=" + ";".join(handlers) + ";\n")
        defaults.extend(h + "=" + name + ".desktop;" for h in handlers)
    # Some login clients exec BROWSER as one path, others use xdg-open.
    wrapper = Path(os.environ["XDG_RUNTIME_DIR"])/"bin/luminux-web"
    wrapper.parent.mkdir(exist_ok=True)
    wrapper.write_text('#!/bin/sh\nexec ' + shlex.join(BROWSER) + ' "$@"\n')
    wrapper.chmod(0o700)
    add("Chromium", [str(wrapper)], ["http", "https"])
    for name, scheme in APPS.values():
        program = "/opt/app/" + name
        if scheme and os.access(program, os.X_OK):
            add(name, [program, *DISPLAY_FLAGS], [scheme])
    path.write_text("\n".join(defaults) + "\n")
    os.environ.update(BROWSER=str(wrapper), AGY_CLI_DISABLE_AUTO_UPDATE="true",
                      DISABLE_AUTOUPDATER="1", FREEBUFF_DISABLE_UPDATE_CHECK="1")


def guest_program(key, send, running):
    name, _ = APPS[key]
    program = "/opt/app/" + name
    if key == "codex-gui":
        args = ["/usr/bin/python3", "-I", "/usr/local/lib/coding_chat.py"]
    elif key == "codex":
        args = ["/usr/bin/xterm", "-fa", "DejaVu Sans Mono", "-fs", "11", "-geometry", "110x32", "-e", program]
    else:
        args = [program, *DISPLAY_FLAGS, "--disable-dev-shm-usage",
                "--gpu-sandbox-failures-fatal", "--gpu-sandbox-start-early"]
    def watch():
        try:
            if os.access(program, os.X_OK) and subprocess.call(args) == 0:
                return
        except OSError:
            pass
        send("app-failed")
    thread = threading.Thread(target=watch, daemon=True)
    running.append(thread)
    thread.start()


def run(port):
    def send(event, **data):
        payload = (json.dumps(dict(event=event, **data)) + "\n").encode("ascii")
        with write_lock:
            while payload:
                n = os.write(port, payload)
                if not n:
                    raise OSError()
                payload = payload[n:]

    write_lock = threading.Lock()
    register_browser()
    if INTEGRATED:
        os.environ["QT_QPA_PLATFORM"] = "wayland" if WAYLAND else "xcb"
    running = []
    t3_endpoint = None

    def ensure_browser(url="", t3=False):
        # Display a local page while the first sandboxed renderer starts.
        # Neither an OAuth request nor a pairing token goes into argv.
        page = Path(os.environ["XDG_RUNTIME_DIR"]) / (secrets.token_hex(16) + ".html")
        if url:
            page.write_text('<!doctype html><meta http-equiv="refresh" content="1">'
                            '<title>Opening…</title><style>body{color-scheme:light dark}</style>')
            page.chmod(0o600)
        target = page.as_uri() if url else ("about:blank" if SYSTEM or INTEGRATED else WELCOME)
        args = ["--class=luminux-coding-t3", "--app=" + target] if t3 else [target]
        browser = subprocess.Popen([*BROWSER, *args])
        running.append(browser)
        deadline = time.monotonic() + 100
        while not isolated_renderer():
            if browser.poll() is not None or time.monotonic() >= deadline:
                page.unlink(missing_ok=True)
                return False
            time.sleep(.35)
        if url:
            # A redirect through an unguessable private file avoids putting
            # secrets into process lists or sending them as a Referer.
            safe = json.dumps(url).replace("<", "\\u003c")
            pending = page.with_suffix(".pending")
            pending.write_text('<!doctype html><meta name="referrer" content="no-referrer">'
                               '<script>location.replace(' + safe + ')</script>')
            pending.chmod(0o600)
            pending.replace(page)
            timer = threading.Timer(120, lambda: page.unlink(missing_ok=True))
            timer.daemon = True
            timer.start()
        return True

    if not SYSTEM and not INTEGRATED and not ensure_browser():
        send("browser-failed")
        return 1
    def benchmark():
        try:
            result = subprocess.check_output(["/usr/bin/python3", "-I", "/usr/local/lib/kvm_bench.py"],
                                             timeout=90)
            send("measure", values=json.loads(result))
        except (ValueError, OSError, subprocess.SubprocessError):
            send("measure", values=[])
    send("ready", **({"wayland": WAYLAND} if INTEGRATED else {}))
    current = None
    active = None
    buf = bytearray()
    used = False
    idle = None
    while True:
        # The last application owns the temporary session. Give Chromium
        # time to hand a launch to an existing instance before powering off.
        if INTEGRATED and used and not select.select([port], [], [], 2)[0]:
            running = [p for p in running if (p.poll() is None if isinstance(p, subprocess.Popen) else p.is_alive())]
            if running or isolated_renderer():
                idle = None
            elif idle is None:
                idle = time.monotonic()
            elif time.monotonic() - idle >= 6:
                send("idle")
                used = False
            continue
        chunk = os.read(port, 8192)
        if not chunk:
            return 0
        buf.extend(chunk)
        if len(buf) > MAX:
            return 1
        while b"\n" in buf:
            line, _, buf = buf.partition(b"\n")
            data = json.loads(line)
            op = data.get("op")
            key = data.get("id")
            if op == "stop":
                return 0
            if op == "result" and current and key == active:
                current.success = data.get("ok") is True
                current.result.set()
                current.close()
                current = active = None
                continue
            if not re.fullmatch("[a-f0-9]{32}", key or ""):
                return 1
            used = True
            idle = None
            if op == "apps" and SYSTEM:
                start_child(["/usr/bin/python3", "-I", "/usr/local/lib/kvm_apps.py"])
            elif op == "bench" and SYSTEM:
                threading.Thread(target=benchmark, daemon=True).start()
            elif op == "app" and data.get("key") in APPS:
                guest_program(data["key"], send, running)
            elif op == "terminal":
                start_child(["/usr/bin/xterm", "-fa", "DejaVu Sans Mono", "-fs", "11", "-title", "Linux workspace" if SYSTEM else "Temporary guest", "-geometry", "100x30"])
            elif op == "tab":
                start_child([*BROWSER, "about:blank"])
            elif op == "t3":
                try:
                    t3 = runpy.run_path("/usr/local/lib/luminux/kvm_t3.py")
                    url = data["url"]
                    if t3_endpoint is None:
                        t3_endpoint = t3["guest"](url)
                    if t3_endpoint != t3["target"](url):
                        raise ValueError()
                except (OSError, ValueError, KeyError):
                    send("t3-failed", id=key)
                    continue
                if not ensure_browser(url, True):
                    send("browser-failed")
                    continue
            elif op == "open":
                url = data["url"]
                if not url.startswith("https://") or not url.isascii() or len(url) > 8192:
                    return 1
                endpoint = data.get("callback")
                if endpoint:
                    if current:
                        current.close()
                    try:
                        current = Returns(endpoint, lambda q, k=key: send("return", id=k, query=q))
                        active = key
                    except (OSError, ValueError):
                        send("failed", id=key)
                        continue
                if not ensure_browser(url):
                    send("browser-failed")
                    continue
            elif op == "show":
                if not ensure_browser():
                    send("browser-failed")
                    continue
            else:
                return 1
            send("opened", id=key)


if __name__ == "__main__":
    if os.getuid() < 10000 or os.getuid() != os.stat("/home/luminux").st_uid:
        sys.exit(1)
    try:
        sys.exit(run(os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY)))
    except (KeyError, ValueError, OSError, TypeError):
        sys.exit(1)
