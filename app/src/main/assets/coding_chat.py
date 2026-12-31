# SPDX-License-Identifier: GPL-3.0-or-later
"""A Cutefish chat window for the managed Linux Codex CLI."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess

from PyQt6.QtCore import QProcess, QProcessEnvironment, QSettings, QTimer, Qt
from PyQt6.QtGui import QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QSizePolicy, QTextEdit,
                             QVBoxLayout, QWidget)

TERMINAL = "/opt/luminux-cutefish/current/usr/bin/cutefish-terminal"
BROWSER = "/tmp/luminux-browser"
DEVICE_PAGE = "https://auth.openai.com/codex/device"
THREAD = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
SANDBOX = "Codex could not sandbox a command. Check bubblewrap and user namespaces. In PRoot, try native chroot."
LOGIN = "Open Sign in and finish in Terminal, then send your message again."
LIMIT = 1024 * 1024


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
        first, other = ((self.browser, self.device) if env.get("LUMINUX_PIDS") == "private"
                        else (self.device, self.browser))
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
        for control in (self.choose, self.login, self.device_page, self.reset, self.prompt):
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
        self.device_page.hide()
        # The terminal needs Cutefish's relocated libraries. The managed
        # launcher restores the provider's ordinary Linux environment.
        args = ["run", "codex", "login"]
        if device:
            args.append("--device-auth")
        try:
            subprocess.Popen([TERMINAL, "-e", "/usr/bin/python3", str(Path(__file__).with_name("coding_tools.py")),
                              *args], cwd=Path.home(), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.status.setText("Could not open Cutefish Terminal. Run " + " ".join(args[1:]) + " there.")
            return
        if device:
            can_open = os.access(BROWSER, os.X_OK)
            alternative = " or use the device page button" if can_open else ""
            self.status.setText(f"Keep Terminal open. When it shows your code, open {DEVICE_PAGE} "
                                f"on Android{alternative}. Enter only your own code.")
            self.device_page.setVisible(can_open)
        else:
            self.status.setText("Keep Terminal open while signing in. If the browser can’t return, try a device code.")

    def open_device_page(self):
        # Only on request, after the user sees a code. The CLI owns the
        # terminal and polling. Never capture its output or forward a code.
        self.device_page.hide()
        try:
            subprocess.Popen([BROWSER, "--login", DEVICE_PAGE], cwd=Path.home(), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.status.setText(f"Enter the code from Terminal at {DEVICE_PAGE}. Keep Terminal open until signed in.")
        except OSError:
            self.status.setText(f"Open {DEVICE_PAGE} in your Android browser and enter your own code from Terminal.")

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
    from coding_tools import identify_window
    identify_window(app, "codex")
    window = Chat(program, env)
    window.show()
    return app.exec()
