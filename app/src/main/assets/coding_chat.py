# SPDX-License-Identifier: GPL-3.0-or-later
"""A Cutefish chat window for the managed Linux Codex CLI."""
import json
import os
from pathlib import Path
import re
import signal
import stat
import tempfile
import time
from urllib.parse import parse_qsl

from PyQt6.QtCore import QIODevice, QProcess, QProcessEnvironment, QSaveFile, QSettings, QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QSizePolicy, QTextEdit,
                             QVBoxLayout, QWidget)

BROWSER = "/tmp/luminux-browser"
DEVICE_PAGE = "https://auth.openai.com/codex/device"
THREAD = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
SANDBOX = "Codex could not sandbox a command. Check bubblewrap and user namespaces. In PRoot, try native chroot."
LOGIN = "Choose Sign in and finish in your browser, then send your message again."
LIMIT = 1024 * 1024


def codex_authorization(target):
    """Check the app-server grant even when the host browser launcher is absent."""
    if (not isinstance(target, str) or len(target) > 8192 or not target.isascii()
            or re.search(r"[\s\x00-\x1f\x7f#;\\]|%(?![0-9a-fA-F]{2})", target)):
        return False
    endpoint, _, query = target.partition("?")
    if endpoint not in ("https://auth.openai.com/oauth/authorize", "https://auth.openai.com/api/accounts/authorize"):
        return False
    try:
        entries = parse_qsl(query, strict_parsing=True, keep_blank_values=True, errors="strict", max_num_fields=36)
    except ValueError:
        return False
    args = dict(entries)
    names = {name.lower() for name in args}
    if (len(names) != len(entries) or names.intersection({
            "token", "access_token", "id_token", "id_token_hint", "code", "code_verifier",
            "client_secret", "password", "refresh_token"})
            or any(not name or not name.isprintable() or not value.isprintable() for name, value in entries)):
        return False
    callback = re.fullmatch(r"http://(?:localhost|127\.0\.0\.1|\[::1\]):([1-9][0-9]{3,4})/auth/callback",
                            args.get("redirect_uri", ""))
    return bool(callback and 1024 <= int(callback[1]) <= 65535 and args.get("client_id", "").strip()
                and args.get("state", "").strip() and args.get("response_type") == "code"
                and args.get("code_challenge_method") == "S256"
                and re.fullmatch(r"[A-Za-z0-9_-]{43}", args.get("code_challenge", "")))


def problem(message):
    """Never present a raw diagnostic, a tool result or a sign-in URL."""
    text = message.lower()
    if any(part in text for part in ("unauthorized", "401", "sign in", "login", "authentication", "api key", "api_key")):
        return LOGIN
    if any(part in text for part in ("bwrap", "bubblewrap", "user namespace", "landlock", "sandbox error",
                                      "failed to start sandbox", "sandbox setup", "sandbox unavailable")):
        return SANDBOX
    if "git repo" in text or "trusted directory" in text:
        return "Choose a Git project. Codex requires a repository for this action."
    if "rate limit" in text or "usage limit" in text or "429" in text:
        return "Codex reached a usage limit. Check your plan or try again later."
    if "connection" in text or "timed out" in text:
        return "Codex lost its connection. Check the network and try again."
    return ""


class Turn:
    """Consume bounded JSONL records. Only assistant replies reach the transcript."""
    def __init__(self):
        self.pending = b""
        self.discard = False
        self.thread = self.reply = self.error = ""
        self.completed = self.failed = self.blocked = False

    def feed(self, data):
        lines = (self.pending + data).split(b"\n")
        self.pending = lines.pop()
        for line in lines:
            if not self.discard and len(line) <= LIMIT:
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict):
                    self.event(event)
            self.discard = False
        if self.discard or len(self.pending) > LIMIT:
            self.pending = b""
            self.discard = True

    def event(self, event):
        kind = event.get("type")
        if kind == "thread.started":
            ident = event.get("thread_id")
            if isinstance(ident, str) and THREAD.fullmatch(ident):
                self.thread = ident
        elif kind == "turn.completed":
            self.completed = True
        elif kind in ("turn.failed", "error"):
            self.failed |= kind == "turn.failed"
            self.error = problem(str(event.get("error", event.get("message", "")))) or self.error
        elif kind == "item.completed":
            item = event.get("item")
            if not isinstance(item, dict):
                return
            text = item.get("text")
            if item.get("type") == "agent_message" and item.get("phase") != "commentary" and isinstance(text, str):
                self.reply = text.strip()
            elif item.get("type") == "command_execution" and item.get("exit_code") not in (0, None):
                self.blocked |= problem(str(item.get("aggregated_output", ""))) == SANDBOX


class SignIn(QProcess):
    """One private stdio channel per attempt. Codex owns the listener and credentials."""

    def __init__(self, window, device):
        super().__init__(window)
        self.window = window
        self.kind = "chatgptDeviceCode" if device else "chatgpt"
        self.login_id = None
        self.waiting = 1
        self.done = False
        self.page = None
        self.page_timer = QTimer(self)
        self.page_timer.setSingleShot(True)
        self.page_timer.timeout.connect(self.remove_page)
        self.probe = None
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(lambda: self.end("Sign-in expired. Choose Sign in to try again."))
        self.setStandardErrorFile(QProcess.nullDevice())
        self.setWorkingDirectory(str(Path.home()))
        env = QProcessEnvironment()
        for key, value in window.env.items():
            env.insert(key, value)
        # The GUI owns browser startup for account/login/start.
        env.insert("BROWSER", "/usr/bin/false")
        self.setProcessEnvironment(env)
        self.started.connect(self.initialize)
        self.readyReadStandardOutput.connect(self.read_events)
        self.errorOccurred.connect(self.on_error)
        self.finished.connect(self.cleanup)

    def begin(self):
        self.window.status.setText("Starting sign-in…")
        self.timeout.start(45000)
        self.start(str(self.window.program), ["app-server"])

    def post(self, **message):
        self.write((json.dumps(message) + "\n").encode())

    def initialize(self):
        self.post(id=1, method="initialize", params={"clientInfo": {
            "name": "luminux", "title": "Luminux", "version": "1"}})

    def on_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.cleanup()

    def read_events(self):
        try:
            while not self.done and self.canReadLine():
                line = bytes(self.readLine(65537))
                if len(line) > 65536 or not line.endswith(b"\n"):
                    raise ValueError
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError
                self.handle(event)
            if self.bytesAvailable() > 65536:
                raise ValueError
        except (KeyError, TypeError, ValueError, RecursionError):
            self.end("Codex couldn’t start sign-in. Update Codex in the App Store or try the other sign-in method.")

    def handle(self, event):
        if event.get("method") == "account/login/completed":
            params = event.get("params")
            if (self.login_id and isinstance(params, dict) and params.get("loginId") == self.login_id):
                self.end("Signed in to Codex." if params.get("success") is True else
                         "Sign-in did not complete. Try the other sign-in method.", cancel=False)
            return
        if not self.waiting or event.get("id") != self.waiting or "method" in event:
            return
        result = event.get("result")
        if not isinstance(result, dict):
            raise ValueError
        if self.waiting == 1:
            self.waiting = 2
            self.post(method="initialized")
            self.post(id=2, method="account/login/start", params={"type": self.kind})
            return
        ident = result.get("loginId")
        if (result.get("type") != self.kind or not isinstance(ident, str) or not ident
                or len(ident) > 256 or not ident.isprintable()):
            raise ValueError
        self.waiting = 0
        self.login_id = ident
        if self.kind == "chatgptDeviceCode":
            code = result.get("userCode")
            if (result.get("verificationUrl") != DEVICE_PAGE or not isinstance(code, str)
                    or not re.fullmatch(r"[A-Za-z0-9-]{6,32}", code)):
                raise ValueError
            self.window.status.setText(f"Enter {code} at {DEVICE_PAGE}. Keep this code private.")
            self.window.device_page.show()
            self.timeout.start(600000)
        else:
            target = result.get("authUrl")
            if not codex_authorization(target):
                raise ValueError
            self.window.status.setText("Finish signing in with your Cutefish browser. Choose Stop to cancel.")
            self.timeout.start(180000)
            self.open_browser(target)

    def open_browser(self, target):
        if self.done:
            return
        def failed():
            self.end("Couldn’t open the sign-in page. Check your Cutefish browser and try again.")
        if self.window.env.get("LUMINUX_INTEGRATED") == "1":
            try:
                self.guest_browser(target, failed)
            except (KeyError, OSError, ValueError):
                failed()
            return
        # The browser validates the provider, PKCE parameters and callback
        # before detaching. No authorization URL is written to the transcript.
        child = QProcess(self)
        child.setStandardOutputFile(QProcess.nullDevice())
        child.setStandardErrorFile(QProcess.nullDevice())
        child.errorOccurred.connect(lambda error: failed() if error == QProcess.ProcessError.FailedToStart else None)
        child.finished.connect(lambda code, status: failed() if code or status != QProcess.ExitStatus.NormalExit else None)
        child.start(BROWSER, ["--codex"])
        child.write(target.encode("ascii"))
        child.closeWriteChannel()

    def guest_browser(self, target, failed):
        # Chromium and the listener share the guest loopback address. Hand
        # off a private page only after a sandboxed renderer is running.
        import runpy
        runtime = Path(self.window.env["XDG_RUNTIME_DIR"])
        info = runtime.lstat()
        browser = self.window.env["BROWSER"]
        if (not runtime.is_absolute() or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077
                or browser != str(runtime / "bin/luminux-web")):
            raise ValueError
        if self.page:
            return
        isolated = runpy.run_path("/usr/local/lib/kvm_agent.py")["isolated_renderer"]
        with tempfile.NamedTemporaryFile(dir=runtime, suffix=".html", delete=False) as page:
            self.page = Path(page.name)
            page.write(b'<!doctype html><meta http-equiv="refresh" content="1"><title>Opening Codex...</title>')
        child = QProcess()
        child.setProgram(browser)
        child.setArguments([self.page.as_uri()])
        child.setStandardOutputFile(QProcess.nullDevice())
        child.setStandardErrorFile(QProcess.nullDevice())
        if not child.startDetached()[0]:
            raise OSError

        deadline = time.monotonic() + 100

        def ready():
            if time.monotonic() >= deadline:
                failed()
                return
            if self.done or not isolated():
                return
            self.probe.stop()
            safe = json.dumps(target).replace("<", "\\u003c")
            data = ('<!doctype html><meta name="referrer" content="no-referrer">'
                    '<script>location.replace(' + safe + ')</script>').encode("ascii")
            pending = QSaveFile(str(self.page))
            if (not pending.open(QIODevice.OpenModeFlag.WriteOnly) or pending.write(data) != len(data)
                    or not pending.commit()):
                failed()
                return
            self.page_timer.start(120000)
        self.probe = QTimer(self)
        self.probe.timeout.connect(ready)
        self.probe.start(300)

    def remove_page(self):
        if self.probe:
            self.probe.stop()
            self.probe.deleteLater()
            self.probe = None
        self.page_timer.stop()
        if self.page:
            try:
                self.page.unlink(missing_ok=True)
            except OSError:
                pass  # Guest runtime storage is private and ephemeral.
            self.page = None

    def end(self, message, *, cancel=True):
        if self.done:
            return
        self.done = True
        self.remove_page()
        self.timeout.stop()
        self.window.device_page.hide()
        self.window.status.setText(message)
        if cancel and self.login_id:
            self.post(id=3, method="account/login/cancel", params={"loginId": self.login_id})
        self.login_id = None
        self.closeWriteChannel()
        # Give Codex time to release its listener. Kill only this connection's
        # app-server if it doesn't exit after EOF.
        QTimer.singleShot(1500, self.kill)

    def cleanup(self):
        self.remove_page()
        if self.window.job is not self:
            return
        self.timeout.stop()
        if not self.done:
            self.window.status.setText("Sign-in stopped. Update Codex in the App Store and try again.")
        self.window.device_page.hide()
        self.window.job = None
        self.window.controls()
        self.deleteLater()
        if self.window.closing:
            self.window.close()


class Chat(QWidget):
    def __init__(self, program: Path, env: dict):
        super().__init__()
        self.program, self.env = program, env
        self.project = self.job = None
        self.thread_id = ""
        self.closing = False
        self.setWindowTitle("Codex · Luminux")
        self.setObjectName("chat")
        self.resize(800, 562)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        header = QHBoxLayout()
        layout.addLayout(header)
        title = QLabel("Codex")
        title.setObjectName("heading")
        header.addWidget(title, 1)
        self.reset = QPushButton("New chat")
        self.login = QPushButton("Sign in")
        self.login.setToolTip("Choose device code or browser sign-in")
        header.addWidget(self.reset)
        header.addWidget(self.login)
        folder = QHBoxLayout()
        layout.addLayout(folder)
        self.choose = QPushButton("Choose project…")
        folder.addWidget(self.choose)
        self.path = QLabel("Select a Git project to begin")
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        self.path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        folder.addWidget(self.path, 1)
        self.history = QTextEdit()
        self.history.setAccessibleName("Conversation")
        self.history.setReadOnly(True)
        self.history.document().setMaximumBlockCount(3000)
        self.history.setPlaceholderText("Ask about your code, investigate a bug or plan a change.\n\n"
                                        "Codex saves chat history in your Linux account. Keep credentials out of chat.")
        layout.addWidget(self.history, 1)
        self.status = QLabel("Read-only by default. Sign in if you haven’t used Codex here.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        instructions = QHBoxLayout()
        instructions.addWidget(self.status, 1)
        self.device_page = QPushButton("Open device page")
        self.device_page.setToolTip(DEVICE_PAGE)
        self.device_page.hide()
        instructions.addWidget(self.device_page)
        layout.addLayout(instructions)
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName("Message to Codex")
        self.prompt.setPlaceholderText("Ask Codex…   Ctrl+Enter to send")
        self.prompt.setTabChangesFocus(True)
        self.prompt.setFixedHeight(86)
        layout.addWidget(self.prompt)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.write = QCheckBox("Allow project edits for this message")
        self.write.setToolTip("Use the Codex workspace-write sandbox for this turn only.")
        self.stop = QPushButton("Stop")
        self.send = QPushButton("Send")
        self.send.setObjectName("send")
        buttons.addWidget(self.write, 1)
        buttons.addWidget(self.stop)
        buttons.addWidget(self.send)
        self.choose.clicked.connect(self.pick)
        self.reset.clicked.connect(self.new_chat)
        self.methods = QDialog(self)
        self.methods.setWindowTitle("Sign in to Codex")
        options = QVBoxLayout(self.methods)
        explanation = QLabel("Device code works without a browser redirect. Your ChatGPT security settings "
                             "or workspace must allow device code login. If unavailable, use browser sign-in.")
        explanation.setWordWrap(True)
        options.addWidget(explanation)
        self.device = QPushButton("Use a device code")
        self.browser = QPushButton("Sign in with browser")
        private = env.get("LUMINUX_PIDS") == "private" or env.get("LUMINUX_INTEGRATED") == "1"
        first, other = (self.browser, self.device) if private else (self.device, self.browser)
        options.addWidget(first)
        options.addWidget(other)
        cancel = QPushButton("Cancel")
        options.addWidget(cancel)
        first.setObjectName("preferred")
        first.setDefault(True)
        first.setFocus()
        self.methods.resize(384, 220)
        self.login.clicked.connect(self.methods.open)
        self.device.clicked.connect(lambda: self.sign_in(True))
        self.browser.clicked.connect(lambda: self.sign_in(False))
        cancel.clicked.connect(self.methods.reject)
        self.device_page.clicked.connect(self.open_device_page)
        self.stop.clicked.connect(self.cancel)
        self.send.clicked.connect(self.submit)
        self.prompt.textChanged.connect(self.controls)
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(key), self).activated.connect(self.send.click)
        self.controls()
        self.theme()

    def theme(self):
        prefs = QSettings(str(Path.home() / ".config/cutefish/services.conf"), QSettings.Format.IniFormat)
        dark = prefs.value("Appearance/DarkMode", self.palette().window().color().lightness() < 128, type=bool)
        bg, card, ink, rim, muted = (("#1d1d1e", "#2c2c2e", "#f4f5f6", "#454548", "#b7bbc4") if dark else
                                     ("#f5f6fa", "#ffffff", "#232631", "#dce1e8", "#545c70"))
        self.setStyleSheet(f"""
            #chat {{ background:{bg}; }}
            QWidget {{ color:{ink}; font-size:14px; }}
            QLabel#heading {{ font-size:23px; font-weight:700; }}
            QPushButton, QTextEdit, QPlainTextEdit {{ background:{card}; padding:8px 12px;
                border:1px solid {rim}; border-radius:12px; }}
            QPushButton:hover, QPushButton:focus, QPlainTextEdit:focus {{ border-color:#4183ed; }}
            #send:enabled, #preferred:enabled {{ background:#0964d4; color:white; padding:8px 20px; }}
            QPushButton:disabled, QCheckBox:disabled {{ color:{muted}; background:{bg}; }}
        """)

    def controls(self):
        idle = self.job is None
        for control in (self.choose, self.login, self.reset, self.prompt):
            control.setEnabled(idle)
        self.write.setEnabled(idle and self.project is not None)
        self.send.setEnabled(idle and self.project is not None and bool(self.prompt.toPlainText().strip()))
        self.stop.setEnabled(not idle)

    def pick(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a Git project", str(self.project or Path.home()))
        if not folder:
            return
        try:
            project = Path(folder).resolve(strict=True)
            if project in (Path("/"), Path.home().resolve()) or not (project / ".git").exists():
                self.status.setText("Choose a specific project folder containing .git.")
                return
        except (OSError, RuntimeError):
            self.status.setText("Could not read that folder. Check storage and try again.")
            return
        if project != self.project:
            self.project = project
            self.path.setText(str(project))
            self.new_chat()

    def new_chat(self):
        self.device_page.hide()
        self.thread_id = ""
        self.history.clear()
        self.prompt.clear()
        self.write.setChecked(False)
        self.status.setText("New chat · Read-only")
        self.controls()
        self.prompt.setFocus()

    def sign_in(self, device):
        self.methods.accept()
        if self.job is not None:
            return
        self.device_page.hide()
        self.job = SignIn(self, device)
        self.controls()
        self.job.begin()

    def open_device_page(self):
        if isinstance(self.job, SignIn):
            self.job.open_browser(DEVICE_PAGE)

    def message(self, author, text):
        cursor = QTextCursor(self.history.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        title = QTextCharFormat()
        title.setFontWeight(700)
        cursor.insertText(("\n\n" if cursor.position() else "") + author + "\n", title)
        cursor.insertText(text, QTextCharFormat())
        self.history.setTextCursor(cursor)
        self.history.ensureCursorVisible()

    def submit(self):
        if not self.send.isEnabled():
            return
        self.device_page.hide()
        prompt = self.prompt.toPlainText().strip()
        if len(prompt.encode()) > 65536:
            self.status.setText("Shorten this message to 64 KiB or less.")
            return
        mode = "workspace-write" if self.write.isChecked() else "read-only"
        command = [str(self.program), "exec", "--json", "--ignore-user-config", "--sandbox", mode,
                   "-C", str(self.project)]
        if self.thread_id:
            command.extend(["resume", self.thread_id])
        command.append("-")
        job = self.job = QProcess(self)
        settings = QProcessEnvironment()
        for key, value in self.env.items():
            settings.insert(key, value)
        job.setProcessEnvironment(settings)
        job.setWorkingDirectory(str(self.project))
        self.turn = Turn()
        self.cancelled = False
        self.message("You · " + mode, prompt)
        self.write.setChecked(False)
        self.prompt.setReadOnly(True)
        self.status.setText("Working in " + mode + " mode…")
        self.controls()
        job.readyReadStandardOutput.connect(self.output)
        job.readyReadStandardError.connect(self.diagnostic)
        job.errorOccurred.connect(self.process_error)
        job.finished.connect(self.finish)
        job.started.connect(lambda: self.cancel() if self.cancelled else None)
        # Each request owns its own Linux process group, including command
        # children. The prompt is never part of argv or a shell command.
        job.start("/usr/bin/setsid", command)
        job.write(prompt.encode())
        job.closeWriteChannel()

    def output(self):
        self.turn.feed(bytes(self.job.readAllStandardOutput()))

    def diagnostic(self):
        hint = problem(bytes(self.job.readAllStandardError()).decode(errors="replace"))
        self.turn.error = hint or self.turn.error

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.turn.error = "Could not start Codex. Check the project and the Linux util-linux package."
            self.finish(-1, QProcess.ExitStatus.CrashExit)

    def finish(self, code, status):
        self.output()
        self.diagnostic()
        turn = self.turn
        turn.feed(b"\n")
        self.job.deleteLater()
        self.job = None
        self.prompt.setReadOnly(False)
        if self.cancelled:
            self.status.setText("Stopped. Changes already made may remain in the project.")
        elif code or status != QProcess.ExitStatus.NormalExit or turn.failed or not turn.completed or not turn.reply:
            self.status.setText(turn.error or "Codex did not finish. Check sign-in and update Codex in the App Store.")
        else:
            self.prompt.clear()
            self.message("Codex", turn.reply)
            self.thread_id = turn.thread or self.thread_id
            self.status.setText(SANDBOX if turn.blocked else "Read-only" if self.thread_id else
                                "No session ID returned. Your next message starts a new chat.")
        self.controls()
        self.prompt.setFocus()
        if self.closing:
            self.close()

    def cancel(self):
        if self.job is None:
            return
        if isinstance(self.job, SignIn):
            self.job.end("Sign-in cancelled.")
            return
        self.cancelled = True
        self.status.setText("Stopping…")
        job = self.job
        pid = job.processId()
        if pid > 0:
            try:
                os.killpg(pid, signal.SIGINT)
                # Give the CLI a moment to close its session. A delayed
                # callback must never kill a subsequent chat request.
                def force_stop():
                    if self.job is job and job.processId() == pid:
                        try:
                            os.killpg(pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError):
                            job.kill()
                QTimer.singleShot(1500, force_stop)
            except (ProcessLookupError, PermissionError):
                job.kill()
        else:
            job.kill()

    def closeEvent(self, event):
        if self.job is not None:
            self.closing = True
            self.cancel()
            event.ignore()
        else:
            event.accept()


def launch(program: Path, env: dict):
    app = QApplication.instance() or QApplication(["luminux-codex"])
    app.setApplicationName("Codex")
    if env.get("LUMINUX_INTEGRATED") == "1":
        app.setDesktopFileName("luminux-coding-codex")
    else:
        from coding_tools import identify_window
        identify_window(app, "codex")
    window = Chat(program, env)
    window.show()
    return app.exec()


if __name__ == "__main__":
    program = Path("/opt/app/codex")
    if (os.getenv("LUMINUX_INTEGRATED") != "1" or os.getuid() < 10000
            or os.getuid() != os.stat("/home/luminux").st_uid or not os.access(program, os.X_OK)):
        raise SystemExit(1)
    raise SystemExit(launch(program, os.environ.copy()))
