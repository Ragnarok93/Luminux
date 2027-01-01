# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the guest and host endpoints with synthetic credentials only."""
import http.server
import http.client
import os
import runpy
import socket
import sys
import threading
import time
import types
import urllib.parse
from unittest.mock import patch

browser = runpy.run_path("/tmp/luminux-browser")
api = runpy.run_path("/tmp/kvm_session.py")
agent = runpy.run_path("/tmp/kvm_agent.py")
Bridge = api["Bridge"]


def request(port):
    return "https://auth.openai.com/api/accounts/authorize?" + urllib.parse.urlencode(dict(
        client_id="test", response_type="code", code_challenge="a"*43, code_challenge_method="S256",
        redirect_uri=f"http://127.0.0.1:{port}/auth/callback", state="teststate"))


calls = []
vm = types.SimpleNamespace(installed=lambda: True, launch=lambda url: calls.append(url) or True)
with patch.dict(sys.modules, kvm_session=vm), patch.dict(os.environ, LUMINUX_KVM="1", LUMINUX_PIDS="shared"):
    with patch.dict(browser["route_link"].__globals__, installed_browsers=lambda: {}, default_browser=lambda _: "",
                    select_browser=lambda *args, **kwargs: ""):
        assert browser["route_link"](request(1455)) == 1 and not calls
        launches = []
        with patch.dict(browser["route_link"].__globals__,
                        installed_browsers=lambda: {"firefox-esr": "Firefox ESR", "chromium": "Chromium"},
                        launch_link=lambda name, url: launches.append((name, url)) or ""):
            for chosen in ("", "chromium", "firefox-esr"):
                with patch.dict(browser["route_link"].__globals__, default_browser=lambda _: chosen):
                    assert browser["route_link"](request(1455)) == 0
                    assert launches.pop() == ("firefox-esr", request(1455))
                    assert browser["route_link"]("https://claude.ai/") == 0
                    assert launches.pop() == ("firefox-esr", "https://claude.ai/")
            assert not calls


class Callback(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        calls.append(self.path)
        self.send_response(302)
        self.send_header("Location", "http://127.0.0.1:1/no")
        self.end_headers()


with http.server.HTTPServer(("127.0.0.1", 0), Callback) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = request(server.server_port)
    relay = Bridge(browser)
    req = relay.request(url)
    assert req["url"] == url
    assert relay.request("https://example.com")["op"] == "open"
    try:
        relay.request(url)
    except BlockingIOError:
        pass
    else:
        raise AssertionError("second sign-in must not overwrite state")
    reply = {"id": req["id"], "query": "code=synthetic&state=teststate"}
    assert not relay.result(dict(reply, id="unknown"))
    assert not relay.result(dict(reply, query="state=teststate&code=a&code=b"))
    assert not relay.result(reply) and not calls
    reply["id"] = relay.request(url)["id"]
    assert not relay.result(dict(reply, query="state=wrong&code=synthetic"))
    reply["id"] = relay.request(url)["id"]
    relay.pending = (*relay.pending[:-1], time.monotonic()-1)
    assert not relay.result(reply) and not calls
    # Separate ports simulate the two independent loopback interfaces here.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    reply["id"] = relay.request(url)["id"]
    def deliver(query):
        listener.success = relay.result(dict(reply, query=query))
        listener.result.set()
    listener = agent["Returns"](f"http://127.0.0.1:{port}/auth/callback", deliver)
    try:
        for result in (200, 400):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/auth/callback?" + reply["query"])
            assert conn.getresponse().status == result
            conn.close()
        assert calls == ["/auth/callback?" + reply["query"]]
    finally:
        listener.close()
        server.shutdown()
print("Verified KVM choice, fallback, single return, expiry, port and state binding")
