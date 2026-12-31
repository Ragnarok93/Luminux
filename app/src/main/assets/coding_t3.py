# SPDX-License-Identifier: GPL-3.0-or-later
"""Native T3 Code packages and local session control for Debian ARM64."""
import errno
import fcntl
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import time


RELEASE = "https://api.github.com/repos/pingdotgg/t3code/releases/latest"
DOWNLOAD = "https://github.com/pingdotgg/t3code/releases/download"
TARGETS = {"t3": ("deb", "desktop/t3code"), "t3-web": ("tar.gz", "t3")}
MAX_PAYLOAD = 1536 * 1024 * 1024
MAX_FILES = 100_000


def resolve(app, get_json):
    """Accept one stable GitHub asset with its own release API digest."""
    if app not in TARGETS:
        raise ValueError("Unknown T3 Code edition.")
    fmt, executable = TARGETS[app]
    release = get_json(RELEASE)
    if not isinstance(release, dict) or not isinstance(release.get("assets"), list):
        raise RuntimeError("Invalid T3 Code release metadata.")
    tag = release.get("tag_name")
    if (not isinstance(tag, str) or not re.fullmatch(r"v(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", tag)
            or release.get("draft") or release.get("prerelease")):
        raise RuntimeError("T3 Code has no stable release available.")
    version = tag[1:]
    name = f"T3-Code-{version}-arm64.deb" if app == "t3" else f"t3-{version}-linux-arm64.tar.gz"
    url = f"{DOWNLOAD}/{tag}/{name}"
    assets = [a for a in release["assets"] if isinstance(a, dict) and a.get("name") == name]
    if len(assets) == 1:
        asset = assets[0]
        digest, size = asset.get("digest"), asset.get("size")
        if (asset.get("browser_download_url") == url and asset.get("state") == "uploaded"
                and isinstance(digest, str) and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
                and type(size) is int and 0 < size <= 512 * 1024 * 1024):
            return dict(version=version, url=url, digest=digest[7:], size=size,
                        executable=executable, format=fmt)
    raise RuntimeError("No verified T3 Code release for Linux ARM64. Retry later.")


def _unpack(app, version, stream, dest):
    # Only files from the selected application root. Never install .deb
    # scripts, launchers, package-managed symlinks or setuid helpers.
    # Upstream reuses the Linux tarball for WSL, so its internal folder
    # can be versionless even when the downloaded archive has a version.
    prefixes = ("t3-linux-arm64", f"t3-{version}-linux-arm64")
    archive_root = None
    total = 0
    budget = 0
    with tarfile.open(fileobj=stream, mode="r|", bufsize=256 * 1024) as payload:
        for count, member in enumerate(payload, 1):
            total += member.size
            source = PurePosixPath(member.name)
            parts = source.parts
            if (source.is_absolute() or ".." in parts or len(parts) > 80 or len(member.name) > 1024 or member.size < 0
                    or member.issparse() or count > MAX_FILES or total > MAX_PAYLOAD):
                raise RuntimeError("Unexpected path or size in the T3 Code package.")
            if member.isdir():
                continue
            if app == "t3":
                if len(parts) >= 3 and parts[0] == "opt" and parts[1] in ("T3 Code (Beta)", "T3 Code"):
                    if parts[2:] == ("chrome-sandbox",):
                        # Luminux relies on unprivileged namespace sandboxing.
                        continue
                    target = dest.joinpath("desktop", *parts[2:])
                elif parts == ("usr", "share", "doc", "t3code", "copyright"):
                    target = dest / "copyright"
                else:
                    continue
            elif len(parts) >= 2 and parts[0] in prefixes and archive_root in (None, parts[0]):
                archive_root = parts[0]
                target = dest.joinpath(*parts[1:])
            else:
                raise RuntimeError("Unexpected T3 Code server package layout.")
            if not member.isfile() or not target.resolve().is_relative_to(dest):
                raise RuntimeError("Unsafe file in the T3 Code package.")
            # The release API only reports compressed size. Reserve room
            # for the active installation as the staged release grows.
            if total > budget:
                free = shutil.disk_usage(dest).free - 96 * 1024 * 1024
                if member.size > free:
                    raise OSError(errno.ENOSPC, "Insufficient staging space")
                budget = total + min(free - member.size, 16 * 1024 * 1024)
            target.parent.mkdir(parents=True, exist_ok=True)
            with payload.extractfile(member) as src, target.open("xb") as out:
                shutil.copyfileobj(src, out, 256 * 1024)
                if out.tell() != member.size:
                    raise RuntimeError("Truncated T3 Code archive.")
            target.chmod(0o700 if member.mode & 0o111 else 0o600)


def extract(app, archive, dest, manifest):
    """Unpack an already verified download inside a fresh staging directory."""
    fmt, executable = TARGETS[app]
    dest = dest.resolve(strict=True)
    if manifest["format"] != fmt or manifest["executable"] != executable:
        raise RuntimeError("Unexpected T3 Code package selection.")
    if app == "t3":
        # Stream directly, without a second uncompressed copy on the phone.
        with subprocess.Popen(["/usr/bin/dpkg-deb", "--fsys-tarfile", str(archive)],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            with proc.stdout:
                _unpack(app, manifest["version"], proc.stdout, dest)
                # Consume the tar's trailing padding before waiting on dpkg.
                while proc.stdout.read(65536):
                    pass
            if proc.wait():
                raise RuntimeError("Could not unpack the T3 Code Debian package.")
        required = ("desktop/resources/app.asar",)
    else:
        import gzip
        with gzip.open(archive, "rb") as stream:
            _unpack(app, manifest["version"], stream, dest)
        required = ("client/index.html", "lib/libatomic.so.1")
    if not all((dest / item).is_file() for item in (executable, *required)):
        raise RuntimeError("The T3 Code package is incomplete.")
    with (dest / executable).open("rb") as binary:
        header = binary.read(20)
    if (header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00"
            or not os.access(dest / executable, os.X_OK)):
        raise RuntimeError("Expected the executable Linux ARM64 build of T3 Code.")
    return executable


def command(app, executable):
    if app == "t3-web":
        return [str(executable)]
    # The desktop's own Linux CLI shim runs this entry under Electron's
    # embedded Node runtime. No extra Node installation or second download.
    entry = executable.parent / "resources/app.asar/apps/server/dist/bin.mjs"
    return ["/usr/bin/env", "ELECTRON_RUN_AS_NODE=1", str(executable), str(entry)]


class DesktopUnavailable(RuntimeError):
    """A sanitized early startup failure, safe to show in the server window."""


def _clean_env(env, *, identity):
    result = env.copy()
    for key in ("LD_LIBRARY_PATH", "ELECTRON_RUN_AS_NODE", "ELECTRON_DISABLE_SANDBOX", "ELECTRON_NO_ASAR",
                "CHROME_DEVEL_SANDBOX", "NODE_OPTIONS", "NODE_PATH", "GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE",
                "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES", "LIBGL_ALWAYS_SOFTWARE",
                "LUMINUX_REQUIRE_ZINK", "EGL_PLATFORM", "LIBGL_KOPPER_DRI2", "MESA_VK_WSI_DEBUG", "NODEVICE_SELECT"):
        result.pop(key, None)
    if not identity or result.get("LD_PRELOAD") != "/tmp/coding-runtime/coding-identity.so":
        result.pop("LD_PRELOAD", None)
    return result


def _desktop(executable, env):
    """Launch a verified Electron app under Wayland without weakening its sandbox."""
    app_id = {"ChatGPT": "chatgpt", "antigravity-app": "antigravity",
              "freebuff": "freebuff-desktop", "claude-desktop": "claude-desktop"}.get(Path(executable).name, "t3")
    flags = ["--class=luminux-coding-" + app_id, "--ozone-platform=wayland", "--enable-wayland-ime", "--wayland-text-input-version=3",
             "--disable-dev-shm-usage", "--gpu-sandbox-failures-fatal"]
    # A verified guest Vulkan device can accelerate ANGLE. Keep Wayland
    # presentation on shared memory as in the Luminux web browser.
    accelerated = (env.get("LUMINUX_BROWSER_GPU") in ("xclipse", "adreno")
                   and Path("/tmp/guest-vk.json").is_file() and Path("/tmp/guest-vk.so").is_file())
    for gpu in ([True, False] if accelerated else [False]):
        run_env = _clean_env(env, identity=Path(executable).name == "t3code")
        if gpu:
            run_env.update(NODEVICE_SELECT="1", VK_DRIVER_FILES="/tmp/guest-vk.json",
                           VK_ICD_FILENAMES="/tmp/guest-vk.json")
            graphics = ["--use-gl=angle", "--use-angle=vulkan", "--disable-gpu-compositing"]
        else:
            graphics = ["--disable-gpu", "--gpu-sandbox-start-early"]
        started = time.monotonic()
        with subprocess.Popen([str(executable), *flags, *graphics], env=run_env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as proc:
            # Inspect only bounded local evidence of a graphics startup failure.
            try:
                tail = b""
                while chunk := proc.stderr.read1(8192):
                    tail = (tail + chunk)[-16384:]
                code = proc.wait()
                if code == 0:
                    return True
            finally:
                # Stop only this launcher's child if the session is cancelled.
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        if time.monotonic() - started > 45:
            raise RuntimeError("The app closed unexpectedly. Reopen it from the App Store.")
        # Retry only a failed accelerated launch. Sandbox restrictions
        # must never select a less protected Electron process.
        log = tail.lower()
        if any(key in log for key in SANDBOX_ERRORS) or not gpu or not any(key in log for key in GPU_ERRORS):
            raise DesktopUnavailable(_failure(tail, code))


# T3's headless 'serve' and 'pair' enumerate network interfaces even for
# an explicit loopback host. Android can deny that operation. 'start' and
# 'auth pairing create' both accept an explicit local address without it.
START = ["start", "--host", "127.0.0.1", "--no-browser"]
LOCAL = dict(T3CODE_LAN="false", T3CODE_TAILSCALE_SERVE="false",
             T3CODE_AUTO_BOOTSTRAP_PROJECT_FROM_CWD="false", T3CODE_DISABLE_AUTO_UPDATE="true")
PAIR = re.compile(rb"^ *(?:pairingUrl|Pairing URL|Pair URL): "
                  rb"(http://127\.0\.0\.1:([1-9][0-9]{0,4})/pair#token=[A-Za-z0-9._%+~-]{1,1024})\r?$", re.M)


def _pairing(data):
    match = PAIR.search(data)
    if match and 1024 <= int(match[2]) <= 65535:
        return match[1].decode("ascii")
    return None


SANDBOX_ERRORS = (b"no usable sandbox", b"suid sandbox", b"setuid sandbox", b"namespace sandbox",
                  b"failed to move to new namespace", b"failed to create a user namespace",
                  b"failed to unshare credentials", b"credentials::movetonewusernamespace")
GPU_ERRORS = (b"gpu process", b"egl_not_initialized", b"initialize egl", b"egl initialization failed",
              b"current process is not mono-threaded")


def _failure(output, code=None):
    """Only static messages may reach the user. Output can contain tokens."""
    data = output.lower()
    if any(key in data for key in SANDBOX_ERRORS):
        return "This Linux session could not start the browser sandbox."
    if b"wayland" in data and (b"failed to connect" in data or b"platform failed" in data):
        return "The app could not connect to the Wayland desktop."
    if any(key in data for key in GPU_ERRORS):
        return "The protected graphics process could not start."
    if b"uv_interface_addresses" in data:
        return "Android blocked network discovery. Try the other desktop runtime or update the app."
    if (b"server already owns" in data or b"server already running" in data or
            b"server is already running" in data or b"serveralreadyrunningerror" in data):
        return "A session is already open. Return to that window or close it and retry."
    if b"eaddrinuse" in data:
        return "The local server port is in use. Close other sessions and retry."
    if b"error while loading shared libraries" in data or b"err_dlopen_failed" in data:
        return "A native library could not load. Update the desktop dependencies in the App Store."
    if b"err_module_not_found" in data or b"cannot find module" in data:
        return "An app component is missing. Check for a newer release in the App Store."
    if b"enospc" in data or b"edquot" in data or b"sqlite_full" in data:
        return "Home is out of space. Free some storage and reopen the app."
    if b"sqlite" in data or b"serverownershiperror" in data or b"migration history" in data:
        return "The app could not open its database. Check that Home is writable and the app is up to date."
    if b"boot_id" in data or b"/proc/self/" in data:
        return "The app could not read Linux process information. End the desktop session and start it again."
    if b"eacces" in data or b"eperm" in data:
        return "Linux denied a required operation. Check Home permissions and the selected desktop runtime."
    if code == -signal.SIGSYS:
        return "This runtime blocked a system call. Try the other desktop runtime."
    if code == -signal.SIGKILL or b"out of memory" in data or b"enomem" in data:
        return "The app was stopped. Close unused applications to free memory and retry."
    if code is not None:
        return f"The app stopped with signal {-code}." if code < 0 else f"The app exited with status {code}."
    return "T3 Code stopped. Close other T3 Code sessions and check available storage."


BROWSER = "/tmp/luminux-browser"
PAGE_HEADER = ('<!doctype html><meta name="referrer" content="no-referrer">'
               '<meta http-equiv="refresh" content="0;url=')


def _page_contents(url):
    if _pairing(("Pair URL: " + url).encode()) != url:
        raise ValueError("Invalid local T3 Code link.")
    return (PAGE_HEADER + url + '">').encode("ascii")


def _private_session(folder):
    info = Path(folder).lstat()
    if (not Path(folder).is_absolute() or not stat.S_ISDIR(info.st_mode)
            or info.st_mode & 0o077 or info.st_uid != os.geteuid()):
        raise ValueError("A private session directory is required.")
    return Path(folder)


def _handoff(folder, url):
    """An owner-only redirect page keeps one-time credentials off argv."""
    data = _page_contents(url)
    with tempfile.NamedTemporaryFile(dir=_private_session(folder), prefix="luminux-t3-",
                                     suffix=".html", delete=False) as page:
        page.write(data)
    return Path(page.name)


def valid_browser_target(target):
    """Accept only a token-free T3 origin or our private redirect page."""
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})", target)
    if match:
        return 1024 <= int(match[1]) <= 65535
    name = target.rsplit("/", 1)[-1]
    if not re.fullmatch(r"luminux-t3-[a-z0-9_]{8}\.html", name):
        return False
    try:
        path = _private_session(os.environ["XDG_RUNTIME_DIR"]) / name
        if path.as_uri() != target:
            return False
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or
                    info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_size > 2048):
                return False
            data = stream.read(2049)
        url = data.decode("ascii").removeprefix(PAGE_HEADER).removesuffix('">')
        return data == _page_contents(url)
    except (KeyError, OSError, ValueError):
        return False


WINDOW_REQUEST = Path("/tmp/luminux-t3.request")
WINDOW_URL = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{3,4})/pair#token=[A-Za-z0-9._~-]{8,1024}")
_requests = {}


def _request_lock():
    # Serialize publishers and expiry in the same session. Lock the
    # private session directory so we don't need a second marker file.
    directory = os.open(WINDOW_REQUEST.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_CLOEXEC)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return directory
    except OSError:
        os.close(directory)
        raise


def _expire_requests(force=False):
    if not _requests:
        return
    try:
        directory = _request_lock()
    except OSError:
        return
    try:
        for fd, deadline in list(_requests.items()):
            try:
                # An O_PATH handle pins the inode even after Android
                # consumes it, without delaying its CLOSE_WRITE event.
                if os.path.samestat(WINDOW_REQUEST.lstat(), os.fstat(fd)):
                    if not force and time.monotonic() < deadline:
                        continue
                    WINDOW_REQUEST.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                if not force:
                    continue
            del _requests[fd]
            os.close(fd)
    finally:
        os.close(directory)


def request_window(url):
    """Queue one protected, session-local URL for confirmation by Luminux."""
    match = WINDOW_URL.fullmatch(url)
    if not match or not 1024 <= int(match[1]) <= 65535:
        return False
    _expire_requests()
    try:
        directory = _request_lock()
    except OSError:
        return False
    try:
        fd = os.open(WINDOW_REQUEST, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as marker:
            info = os.fstat(fd)
            ref = os.open(WINDOW_REQUEST, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
            if not os.path.samestat(info, os.fstat(ref)):
                os.close(ref)
                return False
            _requests[ref] = time.monotonic() + 60
            if stat.S_IMODE(info.st_mode) != 0o600:
                os.fchmod(fd, 0o600)
            marker.write(url.encode("ascii"))
        return True
    except OSError:
        return False
    finally:
        os.close(directory)


def _web(cli, env, reason, *, on_ready=None, bundled=False, launcher="t3-web"):
    from PyQt6.QtCore import QProcess, QProcessEnvironment, QTimer, Qt
    from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

    qt = QApplication.instance() or QApplication(["luminux-t3-web"])
    from coding_tools import identify_window
    identify_window(qt, launcher)
    window = QWidget()
    window.setWindowTitle("T3 Code · Local server")
    layout = QVBoxLayout(window)
    layout.setContentsMargins(22, 20, 22, 20)
    layout.setSpacing(12)

    def label(message):
        field = QLabel(message)
        field.setTextFormat(Qt.TextFormat.PlainText)
        field.setWordWrap(True)
        layout.addWidget(field)
        return field

    if reason:
        label(reason)
    state = label("Starting the local T3 Code server…")
    instructions = label("Keep this window open while working. Closing it stops the server. "
                         "Choose Supervised permissions in T3 Code before starting a thread.")
    hint = label("Use a sandboxed browser. A pairing link gives access to your projects. Keep it private.")
    android = QPushButton("Open in Luminux", window)
    layout.addWidget(android)
    if on_ready is None:
        android.hide()
    row = QHBoxLayout()
    layout.addLayout(row)
    browse = QPushButton("Open browser")
    browse.setToolTip("Use the default browser in Cutefish")
    copy = QPushButton("Copy pairing link")
    store = QPushButton("Find T3 Code Web")
    store.hide()
    stop = QPushButton("Stop")
    for button in (browse, copy, store, stop):
        row.addWidget(button)
    window.resize(500, window.sizeHint().height())
    server = QProcess(window)
    runtime = QProcessEnvironment()
    for key, value in env.items():
        runtime.insert(key, value)
    server.setProcessEnvironment(runtime)
    server.setStandardInputFile(QProcess.nullDevice())
    server.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    can_browse = os.access(BROWSER, os.X_OK)
    pending = bytearray()
    link = None
    expires = 0
    closing = False
    pairing_action = None
    pages = set()
    pairing = QProcess(window)
    pairing.setProcessEnvironment(runtime)
    pairing.setStandardInputFile(QProcess.nullDevice())
    pairing.setStandardErrorFile(QProcess.nullDevice())

    def controls(ready):
        android.setEnabled(ready and on_ready is not None)
        browse.setEnabled(ready and can_browse)
        copy.setEnabled(ready)

    def detached(program, arguments):
        result = QProcess.startDetached(program, arguments)
        return result[0] if isinstance(result, tuple) else result

    def find_web():
        if not detached("/tmp/luminux-store", ["--search", "T3 Code Web"]):
            hint.setText("Open the App Store and choose AI → T3 Code Web.")

    def open_browser(url):
        nonlocal expires
        if not url or server.state() != QProcess.ProcessState.Running:
            return
        target = url.partition("/pair")[0]
        try:
            page = _handoff(env["XDG_RUNTIME_DIR"], url)
            pages.add(page)
            target = page.as_uri()

            def clear():
                page.unlink(missing_ok=True)
                pages.discard(page)

            QTimer.singleShot(20000, clear)
        except (KeyError, OSError, ValueError):
            pass  # Leave the origin available for an already-paired browser.
        opened = detached(BROWSER, ["--t3", target])
        if opened and target.startswith("file:"):
            expires = 0
        status = ("Opening your default Cutefish browser." if opened else "Couldn’t start the browser.")
        hint.setText(status + (" If the workspace stays closed, choose Open in Luminux."
                               if on_ready else " Copy a private pairing link if prompted."))

    def copy_link(url):
        qt.clipboard().setText(url)
        hint.setText("Private link copied in Linux. Paste it into your browser’s address bar. To use "
                     "Android, transfer it through Clipboard and files first.")

    def open_window(url):
        nonlocal expires
        expires = 0
        try:
            accepted = on_ready(url)
        except Exception:
            # The callback can hold a credential. Never log its error.
            accepted = False
        if accepted:
            hint.setText("Confirm the T3 Code window in Luminux. Choose Open in Luminux to request a fresh link.")
        else:
            hint.setText("Check Luminux for a pending request. Try again in a minute or copy a private pairing link.")

    def fresh(action):
        nonlocal expires, pairing_action
        if time.monotonic() < expires:
            expires = 0
            action(link)
            return
        pairing_action = action
        controls(False)
        hint.setText("Creating a fresh one-time link…")
        pairing.start(cli[0], [*cli[1:], "auth", "pairing", "create", "--base-url", link.partition("/pair")[0]])

    def paired(code, status):
        if closing or server.state() != QProcess.ProcessState.Running:
            return
        value = _pairing(bytes(pairing.readAllStandardOutput()))
        if (code == 0 and status == QProcess.ExitStatus.NormalExit and value and link
                and value.partition("/pair")[0] == link.partition("/pair")[0]):
            pairing_action(value)
        else:
            hint.setText("Could not create a local pairing link. Stop the server and reopen T3 Code.")
        controls(server.state() == QProcess.ProcessState.Running)

    def receive():
        nonlocal link, expires
        if closing:
            return
        chunk = bytes(server.readAllStandardOutput())
        pending.extend(chunk)
        if link:
            del pending[:-16384]
            return
        # A token split across reads is incomplete until the newline.
        end = pending.rfind(b"\n")
        if end >= 0:
            link = _pairing(pending[:end + 1])
        del pending[:-16384]
        if link:
            pending.clear()
            if server.state() != QProcess.ProcessState.Running:
                return
            expires = time.monotonic() + 60
            state.setText("Running on this phone at " + link.partition("/pair")[0])
            controls(True)
            if on_ready and env.get("LUMINUX_AI_BROWSER") == "1" and no_browser_namespaces(env):
                open_window(link)
            elif can_browse:
                open_browser(link)
            else:
                hint.setText("Choose Open in Luminux or copy a private pairing link." if on_ready else
                             "Copy a private pairing link for a trusted browser.")

    def finished(code, status):
        _expire_requests(force=True)
        if closing:
            return
        controls(False)
        android.hide()
        browse.hide()
        copy.hide()
        stop.setText("Close")
        pending.extend(bytes(server.readAllStandardOutput()))
        if status == QProcess.ExitStatus.CrashExit:
            code = -abs(code)
        state.setText(_failure(pending[-16384:], code))
        pending.clear()
        instructions.hide()
        if bundled and not link:
            hint.setText("The bundled server uses Electron too. Install T3 Code Web from AI for an "
                         "independent ARM64 server, then reopen T3 Code.")
            store.setVisible(os.access("/tmp/luminux-store", os.X_OK))
        else:
            hint.setText("Check for updates in App Store → AI and reopen T3 Code.")

    def server_error(error):
        # A crash also emits finished with the signal number. Handle it
        # there to avoid discarding the diagnostic tail on the first event.
        if error == QProcess.ProcessError.FailedToStart:
            finished(None, QProcess.ExitStatus.NormalExit)
            state.setText("Linux could not launch the T3 Code server. Check execution permissions in Home.")

    def pairing_error(error):
        if error == QProcess.ProcessError.FailedToStart:
            paired(-1, QProcess.ExitStatus.NormalExit)

    def timeout():
        if not link and server.state() == QProcess.ProcessState.Running:
            state.setText("Still waiting for a local pairing link. Check storage or stop and retry.")

    # An idle Qt event loop otherwise defers Python signal delivery until
    # new output or a click. Never let cancellation escape a Qt callback.
    pulse = QTimer(window)
    pulse.timeout.connect(_expire_requests)
    pulse.start(500)
    controls(False)
    browse.clicked.connect(lambda: fresh(open_browser))
    copy.clicked.connect(lambda: fresh(copy_link))
    android.clicked.connect(lambda: fresh(open_window))
    store.clicked.connect(find_web)
    stop.clicked.connect(window.close)
    pairing.finished.connect(paired)
    pairing.errorOccurred.connect(pairing_error)
    server.readyReadStandardOutput.connect(receive)
    server.finished.connect(finished)
    server.errorOccurred.connect(server_error)
    window.show()
    server.start(cli[0], [*cli[1:], *START])
    QTimer.singleShot(60000, timeout)
    previous = signal.signal(signal.SIGTERM, lambda *_: qt.quit())
    try:
        qt.exec()
    finally:
        closing = True
        window.hide()
        pulse.stop()
        _expire_requests(force=True)
        signal.signal(signal.SIGTERM, previous)
        for proc in (pairing, server):
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.terminate()
                if not proc.waitForFinished(6000):
                    proc.kill()
                    proc.waitForFinished(2000)
        for page in pages:
            page.unlink(missing_ok=True)


def no_browser_namespaces(env):
    return env.get("LUMINUX_PIDS") != "private" or env.get("LUMINUX_BROWSER_NS") == "unavailable"


def launch(app, executable, env, *, standalone=None, on_ready=None):
    """Run T3 or its local web UI. on_ready may accept a private loopback URL."""
    if os.geteuid() == 0:
        raise RuntimeError("Start T3 Code as your regular desktop user.")
    if app not in TARGETS:
        raise ValueError("Unknown T3 Code edition.")
    env = _clean_env(env, identity=True)
    for key in ("T3CODE_BOOTSTRAP_FD", "T3CODE_DEV_AUTH_TOKEN",
                "T3CODE_HOST", "T3CODE_DEV_ALLOWED_ORIGINS", "T3CODE_TAILSCALE_SERVE_PORT",
                "T3CODE_PORT", "T3CODE_MODE", "T3CODE_SERVER_BROWSER_SANDBOX", "VITE_DEV_SERVER_URL"):
        env.pop(key, None)
    # The Store owns the extracted desktop. Its launcher must not prompt
    # for a privileged, distro-wide update independent of the Store toggle.
    env.update(LOCAL)
    reason = ""
    launcher = app
    if app == "t3":
        if env.get("LUMINUX_AI_BROWSER") == "1" and no_browser_namespaces(env):
            reason = "Using a local workspace on this kernel."
        elif env.get("LUMINUX_PIDS") in ("private", "shared"):
            try:
                if _desktop(executable, env):
                    return
                reason = "The desktop app could not start."
            except DesktopUnavailable as exc:
                reason = str(exc)
            except OSError:
                reason = "Linux could not launch the T3 Code desktop executable."
        else:
            reason = "PRoot uses a local server because the desktop sandbox may be unavailable."
        # The desktop CLI runs under the very same Electron executable.
        # Prefer the separately verified ARM64 server whenever available.
        if standalone is not None:
            app, executable = "t3-web", standalone
            reason += " Trying T3 Code Web."
        else:
            reason += " Trying the bundled server."
    _web(command(app, executable), env, reason, on_ready=on_ready, bundled=app == "t3", launcher=launcher)
