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

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/assets"))
import coding_chat as chat

IDENT = "0199a213-81c0-7800-8aa1-bbab2a035a53"
FAKE = r'''#!/usr/bin/python3
import json, os, sys, time
from pathlib import Path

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
        self.project = self.home / "My project $(echo bad)"
        self.project.mkdir()
        (self.project / ".git").mkdir()
        self.window = chat.Chat(self.program, dict(os.environ, MANAGED="yes", IDENT=IDENT))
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

    def test_sign_in(self):
        with patch.object(chat.subprocess, "Popen") as spawn:
            self.window.login.click()
            args = spawn.call_args.args[0]
            self.assertEqual(args[:2], [chat.TERMINAL, "-e"])
            self.assertEqual(args[-3:], ["run", "codex", "login"])
            self.assertNotIn("shell", spawn.call_args.kwargs)
            spawn.side_effect = OSError
            self.window.login.click()
            self.assertIn("Could not open", self.window.status.text())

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
