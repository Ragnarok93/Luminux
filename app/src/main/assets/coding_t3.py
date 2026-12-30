# SPDX-License-Identifier: GPL-3.0-or-later
"""Native T3 Code packages and local session control for Debian ARM64."""
import errno
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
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


def _desktop(executable, env):
    flags = ["--ozone-platform=wayland", "--enable-wayland-ime", "--disable-dev-shm-usage",
             "--gpu-sandbox-failures-fatal"]
    # A verified guest Vulkan device can accelerate ANGLE. Keep Wayland
    # presentation on shared memory as in the Luminux web browser.
    accelerated = (env.get("LUMINUX_BROWSER_GPU") in ("xclipse", "adreno")
                   and Path("/tmp/guest-vk.json").is_file() and Path("/tmp/guest-vk.so").is_file())
    for gpu in ([True, False] if accelerated else [False]):
        run_env = env.copy()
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
            tail = b""
            while chunk := proc.stderr.read1(8192):
                tail = (tail + chunk)[-16384:]
            if proc.wait() == 0:
                return True
        if time.monotonic() - started > 45:
            raise RuntimeError("T3 Code closed unexpectedly. Reopen it from the App Store.")
        if not any(key in tail.lower() for key in (b"gpu process", b"egl_not_initialized", b"initialize egl")):
            break
    return False


# The link grants access to a coding session. Never persist server output,
# pass it to Android, or open a URL for any other host or protocol.
PAIR = re.compile(rb"^Pairing URL: (http://127\.0\.0\.1:([1-9][0-9]{0,4})/pair#token=[A-Za-z0-9._%+~-]{1,1024})\r?$", re.M)


def _pairing(data):
    match = PAIR.search(data)
    if match and int(match[2]) <= 65535:
        return match[1].decode("ascii")
    return None


def _web(cli, env, reason):
    from PyQt6.QtCore import QProcess, QProcessEnvironment, QTimer, Qt
    from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

    qt = QApplication.instance() or QApplication(["luminux-t3-web"])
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
    label("Keep this window open while working. Closing it stops the server. "
          "Choose Supervised permissions in T3 Code before starting a thread.")
    hint = label("Use a sandboxed browser. A pairing link gives access to your projects. Keep it private.")
    row = QHBoxLayout()
    layout.addLayout(row)
    browse = QPushButton("Open Chromium")
    copy = QPushButton("Copy pairing link")
    stop = QPushButton("Stop")
    for button in (browse, copy, stop):
        row.addWidget(button)
    window.resize(500, window.sizeHint().height())
    server = QProcess(window)
    runtime = QProcessEnvironment()
    for key, value in env.items():
        runtime.insert(key, value)
    server.setProcessEnvironment(runtime)
    server.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    browser = "/tmp/luminux-browser"
    can_browse = os.access(browser, os.X_OK) and os.access("/usr/lib/chromium/chromium", os.X_OK)
    pending = bytearray()
    link = None
    unused = False
    pairing = QProcess(window)
    pairing.setProcessEnvironment(runtime)
    pairing.setStandardErrorFile(QProcess.nullDevice())

    def controls(ready):
        browse.setEnabled(ready and can_browse)
        copy.setEnabled(ready)

    def use(url, clipboard):
        if clipboard:
            qt.clipboard().setText(url)
            hint.setText("Private link copied in Linux. To use Android, transfer it through "
                         "Clipboard and files, then paste it into a trusted browser on this phone.")
        else:
            result = QProcess.startDetached(browser, [url])
            opened = result[0] if isinstance(result, tuple) else result
            hint.setText("Use only a sandboxed Chromium window for sign-in." if opened else
                         "Chromium could not start. Copy a new pairing link for the Android browser.")

    def fresh(clipboard):
        nonlocal unused
        if unused:
            unused = False
            use(link, clipboard)
            return
        controls(False)
        hint.setText("Creating a fresh one-time link…")
        pairing.setProperty("copy", clipboard)
        pairing.start(cli[0], [*cli[1:], "pair"])

    def paired(*_):
        value = _pairing(bytes(pairing.readAllStandardOutput()))
        if value and link and value.partition("/pair")[0] == link.partition("/pair")[0]:
            use(value, pairing.property("copy"))
        else:
            hint.setText("Could not create a local pairing link. Stop the server and reopen T3 Code.")
        controls(server.state() == QProcess.ProcessState.Running)

    def receive():
        nonlocal link, unused
        chunk = bytes(server.readAllStandardOutput())
        if link:
            return
        pending.extend(chunk)
        # A token split across reads is incomplete until the newline.
        end = pending.rfind(b"\n")
        if end >= 0:
            link = _pairing(pending[:end + 1])
        del pending[:-16384]
        if link:
            pending.clear()
            state.setText("Running on this phone at " + link.partition("/pair")[0])
            controls(True)
            if can_browse and env.get("LUMINUX_PIDS") == "private":
                use(link, False)
            else:
                unused = True
                hint.setText("Copy a private pairing link for your Android browser, or use sandboxed Chromium.")

    def finished(*_):
        controls(False)
        stop.setText("Close")
        state.setText("T3 Code stopped. Close any other T3 Code session and check available storage. "
                      "If the desktop runtime failed, try the standalone T3 Code server.")

    def timeout():
        if not link and server.state() == QProcess.ProcessState.Running:
            state.setText("Still waiting for a local pairing link. Check storage or stop and retry.")

    controls(False)
    browse.clicked.connect(lambda: fresh(False))
    copy.clicked.connect(lambda: fresh(True))
    stop.clicked.connect(window.close)
    pairing.finished.connect(paired)
    pairing.errorOccurred.connect(paired)
    server.readyReadStandardOutput.connect(receive)
    server.finished.connect(finished)
    server.errorOccurred.connect(finished)
    window.show()
    server.start(cli[0], [*cli[1:], "serve", "--host", "127.0.0.1"])
    QTimer.singleShot(60000, timeout)
    try:
        qt.exec()
    finally:
        for proc in (pairing, server):
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.terminate()
                if not proc.waitForFinished(6000):
                    proc.kill()
                    proc.waitForFinished(2000)


def launch(app, executable, env):
    if os.geteuid() == 0:
        raise RuntimeError("Start T3 Code as your regular desktop user.")
    env = env.copy()
    for key in ("LD_LIBRARY_PATH", "ELECTRON_RUN_AS_NODE", "ELECTRON_DISABLE_SANDBOX",
                "CHROME_DEVEL_SANDBOX", "NODE_OPTIONS", "GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE",
                "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES", "LIBGL_ALWAYS_SOFTWARE",
                "LUMINUX_REQUIRE_ZINK", "EGL_PLATFORM", "T3CODE_BOOTSTRAP_FD", "T3CODE_DEV_AUTH_TOKEN",
                "T3CODE_PORT", "T3CODE_MODE", "T3CODE_SERVER_BROWSER_SANDBOX"):
        env.pop(key, None)
    env.update(T3CODE_LAN="false", T3CODE_TAILSCALE_SERVE="false")
    reason = ""
    if app == "t3":
        if env.get("LUMINUX_PIDS") in ("private", "shared"):
            if _desktop(executable, env):
                return
            reason = "The desktop app could not start. Trying its bundled local server with protections intact."
        else:
            reason = "PRoot uses the bundled server because the desktop sandbox may be unavailable."
    _web(command(app, executable), env, reason)
