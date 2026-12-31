#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen Codex UI tests. Never connect to an account or launch a real agent."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
import coding_chat as chat

IDENT = "0199a213-81c0-7800-8aa1-bbab2a035a53"
AUTH_URL = ("https://auth.openai.com/oauth/authorize?client_id=example&response_type=code&"
            "redirect_uri=http%3A%2F%2Flocalhost%3A1455%2Fauth%2Fcallback&state=example_state&"
            "code_challenge=" + "A"*43 + "&code_challenge_method=S256&originator=luminux")
FAKE = r'''#!/usr/bin/python3
import json, os, sys, time
from pathlib import Path

if sys.argv[1:] == ["app-server"]:
    assert json.loads(input())["method"] == "initialize"
    print(json.dumps({"id": 1, "result": {}}), flush=True)
    assert json.loads(input())["method"] == "initialized"
    start = json.loads(input())
    assert start["method"] == "account/login/start"
    kind = start["params"]["type"]
    result = {"loginId":"attempt", "type":kind}
    if kind == "chatgpt":
        result.update(authUrl=os.environ["AUTH_URL"])
    else:
        result.update(verificationUrl="https://auth.openai.com/codex/device", userCode="ABCD-1234")
    if Path("bad-url").exists():
        result.update(authUrl="https://evil.invalid/")
    print(json.dumps({"id": 2, "result": result}), flush=True)
    def complete(attempt, success=True):
        print(json.dumps({"method": "account/login/completed",
                          "params": {"loginId": attempt, "success": success, "error": "secret-diagnostic"}}), flush=True)
    complete("different")
    if Path("cancel").exists() or Path("bad-url").exists():
        message = json.loads(input())
        assert message["method"] == "account/login/cancel" and message["params"]["loginId"] == "attempt"
        Path("cancelled").touch()
    else:
        for _ in range(300):
            if Path("browser").exists():
                break
            time.sleep(.01)
        assert Path("browser").exists()
        complete("attempt", not Path("fail").exists())
    sys.exit(0)

prompt = sys.stdin.read()
Path("request").write_text(json.dumps([sys.argv[1:], prompt, os.getenv("MANAGED")]))
def emit(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)
if prompt == "wait":
    time.sleep(30)
if prompt == "login":
    print("401 Unauthorized secret-diagnostic", file=sys.stderr)
    sys.exit(1)
if prompt == "sandbox":
    emit("turn.failed", error={"message":"bwrap: creating user namespace failed secret-diagnostic"})
    sys.exit(0)
emit("thread.started", thread_id=os.environ["IDENT"])
emit("turn.started")
emit("item.completed", item={"type":"command_execution", "aggregated_output":"secret-diagnostic"})
emit("item.completed", item={"type":"reasoning", "text":"secret-diagnostic"})
emit("item.completed", item={"type":"agent_message", "phase":"commentary", "text":"secret-diagnostic"})
if prompt != "empty":
    emit("item.completed", item={"type":"agent_message", "text":"Answer <img src='test'> λ"})
if prompt != "partial":
    emit("turn.completed", usage={})
if prompt == "failed":
    sys.exit(9)
'''


class ChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = chat.QApplication.instance() or chat.QApplication(["test"])
        cls.qt.setQuitOnLastWindowClosed(False)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.enterContext(patch.dict(os.environ, HOME=folder.name))
        self.program = self.home / "fake codex"
        self.program.write_text(FAKE)
        self.program.chmod(0o700)
        self.browser = self.home / "Cutefish browser"
        self.browser.write_text("""#!/usr/bin/python3
import sys
from pathlib import Path
assert sys.argv[1:] == ["--codex"]
Path(__file__).with_name("browser").write_text(sys.stdin.read())
""")
        self.browser.chmod(0o700)
        self.enterContext(patch.object(chat, "BROWSER", str(self.browser)))
        self.project = self.home / "My project $(echo bad)"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        self.window = chat.Chat(self.program, dict(os.environ, MANAGED="yes", IDENT=IDENT, AUTH_URL=AUTH_URL))
        self.window.resize(640, 420)
        self.window.show()
        self.addCleanup(self.close)
        self.pick(self.project)

    def pick(self, folder):
        with patch.object(chat.QFileDialog, "getExistingDirectory", return_value=str(folder)):
            self.window.choose.click()

    def close(self):
        self.window.close()
        self.wait(lambda: self.window.job is None)

    def wait(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.qt.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def send(self, prompt):
        window = self.window
        window.prompt.setPlainText(prompt)
        self.assertTrue(window.send.isEnabled())
        window.send.click()
        self.wait(lambda: window.job is None)
        self.assertNotIn("secret-diagnostic", window.history.toPlainText() + window.status.text())
        args, body, flag = json.loads((self.project / "request").read_text())
        self.assertEqual((body, flag), (prompt, "yes"))
        return args

    def test_permission_prompt_and_follow_up(self):
        window = self.window
        initial = ["exec", "--json", "--ignore-user-config", "--sandbox"]
        directory = ["-C", str(self.project)]
        prompt = "--flag\n$(touch ran) <b>hello</b> λ"
        self.assertEqual(self.send(prompt), initial + ["read-only"] + directory + ["-"])
        self.assertIn(prompt, window.history.toPlainText())
        self.assertIn("Answer <img src='test'> λ", window.history.toPlainText())
        self.assertFalse((self.project / "ran").exists())
        window.write.click()
        follow = directory + ["resume", IDENT, "-"]
        self.assertEqual(self.send("Edit"), initial + ["workspace-write"] + follow)
        self.assertFalse(window.write.isChecked())
        self.assertEqual(self.send("Review"), initial + ["read-only"] + follow)
        window.reset.click()
        self.assertFalse(window.thread_id or window.history.toPlainText())

    def test_project_isolation(self):
        self.send("Review")
        self.pick(self.home)
        self.assertEqual(self.window.project, self.project)
        other = self.home / "another"
        other.mkdir()
        (other / ".git").touch()  # Worktree file
        self.window.write.click()
        self.pick(other)
        self.assertEqual(self.window.project, other)
        self.assertFalse(self.window.thread_id or self.window.write.isChecked() or self.window.history.toPlainText())

    def test_failure_requires_real_completion(self):
        for prompt, hint in [("login", "Sign in"), ("sandbox", "bubblewrap"), ("partial", "did not finish"),
                             ("empty", "did not finish"), ("failed", "did not finish")]:
            self.send(prompt)
            self.assertIn(hint, self.window.status.text())
            self.assertNotIn("Answer", self.window.history.toPlainText())
            self.assertFalse(self.window.thread_id)
            self.assertEqual(self.window.prompt.toPlainText(), prompt)

    def test_cancel_and_close(self):
        for close in (False, True):
            request = self.project / "request"
            request.unlink(missing_ok=True)
            self.window.prompt.setPlainText("wait")
            self.window.send.click()
            self.wait(request.exists)
            self.assertFalse(self.window.send.isEnabled() or self.window.choose.isEnabled())
            if close:
                self.window.close()
            else:
                self.window.stop.click()
            self.wait(lambda: self.window.job is None)
            self.assertIn("Stopped", self.window.status.text())
            self.assertEqual(self.window.isVisible(), not close)

    def test_browser_sign_in_awaits_exact_login_result(self):
        window = self.window
        window.login.click()
        self.assertTrue(window.methods.isVisible())
        window.browser.click()
        self.assertFalse(window.login.isEnabled())
        self.assertFalse(window.device_page.isVisible())
        self.wait(lambda: window.job is None)
        self.assertEqual((self.home / "browser").read_text(), AUTH_URL)
        self.assertEqual(window.status.text(), "Signed in to Codex.")
        self.assertFalse(window.history.toPlainText())
        self.assertTrue(window.login.isEnabled())

    def test_guest_login_never_passes_grant_on_command_line(self):
        window = self.window
        wrapper = self.home / "bin/luminux-web"
        wrapper.parent.mkdir()
        wrapper.write_text("""#!/usr/bin/python3
import sys
from pathlib import Path
assert len(sys.argv) == 2
Path(__file__).parents[1].joinpath("opened").write_text(sys.argv[1])
""")
        wrapper.chmod(0o700)
        window.env.update(LUMINUX_INTEGRATED="1", XDG_RUNTIME_DIR=str(self.home), BROWSER=str(wrapper))
        isolated = False
        with patch("runpy.run_path", return_value={"isolated_renderer": lambda: isolated}):
            window.sign_in(False)
            marker = self.home / "opened"
            self.wait(marker.exists)
            page = Path(urlsplit(marker.read_text()).path)
            self.assertEqual(marker.read_text(), page.as_uri())
            self.assertEqual(page.parent, self.home)
            self.assertNotIn("example_state", page.read_text())
            isolated = True
            self.wait(lambda: AUTH_URL in page.read_text())
            self.assertEqual(page.stat().st_mode & 0o777, 0o600)
            self.assertIn("no-referrer", page.read_text())
            (self.home / "browser").touch()
            self.wait(lambda: window.job is None)
            self.assertEqual(window.status.text(), "Signed in to Codex.")
            self.assertFalse(page.exists())

    def test_guest_rejects_untrusted_authorization(self):
        self.assertTrue(chat.codex_authorization(AUTH_URL))
        for url in (AUTH_URL + "#fragment", AUTH_URL + "&STATE=other", AUTH_URL + "&client_secret=secret",
                    AUTH_URL.replace("localhost", "example.com"), AUTH_URL.replace("1455", "70000"),
                    AUTH_URL.replace("S256", "plain"), AUTH_URL.replace("oauth", "other"),
                    AUTH_URL.replace("openai.com", "openai.com.invalid"), AUTH_URL.replace("callback", "admin")):
            self.assertFalse(chat.codex_authorization(url))

    def test_cancel_and_invalid_url(self):
        window = self.window
        (self.home / "cancel").touch()
        window.sign_in(True)
        self.wait(window.device_page.isVisible)
        self.assertIn("ABCD-1234", window.status.text())
        window.stop.click()
        self.wait(lambda: window.job is None)
        self.assertTrue((self.home / "cancelled").exists())
        self.assertIn("cancelled", window.status.text())
        self.assertFalse(window.device_page.isVisible())
        (self.home / "bad-url").touch()
        window.sign_in(False)
        self.wait(lambda: window.job is None)
        self.assertFalse((self.home / "browser").exists())
        self.assertNotIn("evil", window.status.text())
        self.assertNotIn("Signed in", window.status.text())

    def test_device_code_preferred_without_private_pids(self):
        for mode in (None, "shared", "private"):
            window = chat.Chat(self.program, {"LUMINUX_PIDS": mode} if mode else {})
            try:
                window.login.click()
                self.assertEqual(window.device.isDefault(), mode != "private")
                self.assertEqual(window.browser.isDefault(), mode == "private")
                window.methods.reject()
                self.assertIsNone(window.job)
            finally:
                window.close()

    def test_device_code_is_transient_and_never_sent_to_browser(self):
        window = self.window
        window.login.click()
        window.device.click()
        self.wait(window.device_page.isVisible)
        self.assertIn("ABCD-1234", window.status.text())
        self.assertFalse((self.home / "browser").exists())
        self.assertFalse(window.history.toPlainText())
        window.device_page.click()
        self.wait(lambda: window.job is None)
        self.assertEqual((self.home / "browser").read_text(), chat.DEVICE_PAGE)
        self.assertEqual(window.status.text(), "Signed in to Codex.")
        self.assertFalse(window.device_page.isVisible())

    def test_sign_in_rejection_and_timeout(self):
        window = self.window
        (self.home / "fail").touch()
        window.sign_in(False)
        self.wait(lambda: window.job is None)
        self.assertIn("did not complete", window.status.text())
        self.assertNotIn("secret-diagnostic", window.status.text())
        (self.home / "cancel").touch()
        window.sign_in(True)
        self.wait(window.device_page.isVisible)
        window.job.timeout.start(1)
        self.wait(lambda: window.job is None)
        self.assertIn("expired", window.status.text())
        self.assertNotIn("ABCD-1234", window.status.text())

    def test_partial_events_and_invalid_thread(self):
        turn = chat.Turn()
        for chunk in [b"bad\n", b"x" * (chat.LIMIT + 1), b'end\n{"type":"thread.started",',
                      b'"thread_id":"--last"}\n{"type":"item.completed",',
                      b'"item":{"type":"agent_message","text":"hi"}}\n{"type":"turn.completed"}\n']:
            turn.feed(chunk)
        self.assertFalse(turn.thread)
        self.assertTrue(turn.completed)
        self.assertEqual(turn.reply, "hi")


if __name__ == "__main__":
    unittest.main()
