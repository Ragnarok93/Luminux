#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish Wayland browser launcher and desktop web link routing."""
import os
import re
from pathlib import Path
import resource
import stat
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple


class Browser(NamedTuple):
    label: str
    family: str
    path: Path
    channel: str = ""


# Invoke the exact ELF, since a vendor script can consume its exit status
# or add flags from the user's environment. Preserve distinct channel profiles.
BROWSERS = {
    "chromium": Browser("Chromium", "chromium", Path("/usr/lib/chromium/chromium")),
    "brave-browser": Browser("Brave", "brave", Path("/opt/brave.com/brave/brave"), "stable"),
    "brave-browser-beta": Browser("Brave Beta", "brave", Path("/opt/brave.com/brave-beta/brave"), "beta"),
    "brave-browser-nightly": Browser("Brave Nightly", "brave", Path("/opt/brave.com/brave-nightly/brave"), "nightly"),
    "vivaldi-stable": Browser("Vivaldi", "vivaldi", Path("/opt/vivaldi/vivaldi-bin"), "stable"),
    "vivaldi-snapshot": Browser("Vivaldi Snapshot", "vivaldi", Path("/opt/vivaldi-snapshot/vivaldi-bin"), "snapshot"),
}
WAYLAND = ["--ozone-platform=wayland", "--enable-wayland-ime", "--wayland-text-input-version=3",
           "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check"]
# Keep Wayland window compositing on SHM. ANGLE can still serve WebGL
# through the verified guest Vulkan ICD without a Vulkan window surface.
ANGLE = ["--use-gl=angle", "--use-angle=vulkan", "--disable-gpu-compositing"]
SANDBOX = (b"no usable sandbox", b"suid sandbox", b"setuid sandbox",
           b"failed to move to new namespace", b"namespace sandbox", b"credentials::movetonewusernamespace",
           b"failed to unshare credentials", b"failed to create a user namespace")
GPU_FAILURE = (b"gpu process isn't usable", b"current process is not mono-threaded",
               b"gpu process launch failed", b"gpu process exited unexpectedly",
               b"failed to initialize egl", b"egl_not_initialized", b"egl initialization failed")


def arm64(binary):
    try:
        with binary.open("rb") as executable:
            header = executable.read(20)
        return (header[:6] == b"\x7fELF\x02\x01" and header[18:20] == b"\xb7\0"
                and os.access(binary, os.X_OK))
    except OSError:
        return False


def report(browser, state, route):
    runtime = os.environ.get("LUMINUX_PIDS", "proot")
    if runtime not in ("shared", "private"):
        runtime = "proot"
    try:
        with tempfile.NamedTemporaryFile(dir="/tmp", delete=False) as f:
            f.write(f"{browser.family} {state} {route} {runtime}\n".encode("ascii"))
        os.replace(f.name, "/tmp/browser.status")
    except OSError:
        pass


def environment(browser, accelerated):
    env = os.environ.copy()
    for key in ("LD_LIBRARY_PATH", "GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE", "VK_DRIVER_FILES",
                "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES", "LUMINUX_REQUIRE_ZINK", "NODEVICE_SELECT",
                "LIBGL_KOPPER_DRI2", "LIBGL_ALWAYS_SOFTWARE", "MESA_VK_WSI_DEBUG", "EGL_PLATFORM",
                "CHROME_DEVEL_SANDBOX", "CHROME_VERSION_EXTRA", "CHROME_USER_DATA_DIR", "CHROME_CONFIG_HOME"):
        env.pop(key, None)
    if browser.channel:
        env["CHROME_VERSION_EXTRA"] = browser.channel
    if accelerated:
        env.update(NODEVICE_SELECT="1",
                   VK_DRIVER_FILES="/tmp/guest-vk.json", VK_ICD_FILENAMES="/tmp/guest-vk.json")
    return env


def gpu_candidate():
    return (os.getenv("LUMINUX_BROWSER_GPU") in ("xclipse", "adreno") and
            Path("/tmp/guest-vk.json").is_file() and Path("/tmp/guest-vk.so").is_file())


def standard_args(args):
    # Desktop entries may request a new window or pass links. Never allow
    # flags from a .desktop file to alter process isolation or profile paths.
    return [arg for arg in args if arg in ("--incognito", "--new-window", "about:blank")
            or arg.startswith(("https://", "http://", "file:///"))]


def graphics_args(route, temporary):
    flags = ANGLE if route == "vulkan" else ["--disable-gpu"]
    if temporary:
        return flags
    # Chromium can skip GPU seccomp if driver startup already created worker
    # threads. On supported builds require a protected process or a fallback.
    # Only start the sandbox early in software mode. A real Vulkan device
    # must first be opened against the guest's session-local ICD.
    protection = ["--gpu-sandbox-failures-fatal"]
    if route != "vulkan":
        protection.append("--gpu-sandbox-start-early")
    return protection + flags


def run(browser, args, env, route):
    once = "--no-sandbox" in args
    gpu = graphics_args(route, once)
    start = time.monotonic()
    try:
        with subprocess.Popen([str(browser.path), *WAYLAND, *gpu, *args], env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as process:
            # Bound memory and never write URLs or profile paths to session logs.
            tail = b""
            watch_gpu = not once and route == "vulkan"
            while chunk := process.stderr.read1(8192):
                tail = (tail + chunk)[-16384:]
                # Chromium can recover in-process, leaving the main window
                # open even though it rejected the accelerated GPU process.
                if watch_gpu and b"current process is not mono-threaded" in tail.lower():
                    report(browser, "normal", "restricted")
                    watch_gpu = False
            status = process.wait()
    except OSError:
        return "The browser executable could not start. Check the Debian installation.", "error"
    if not status or time.monotonic() - start > 45:
        return "", "ok"
    log = tail.lower()
    if any(key in log for key in SANDBOX):
        if os.getenv("LUMINUX_PIDS") == "shared":
            reason = "This kernel shares Android process IDs. The Linux browser sandbox needs private namespaces."
        elif not os.getenv("LUMINUX_PIDS"):
            reason = "The browser could not start its Linux sandbox under PRoot."
        else:
            reason = "This system could not provide the browser’s Linux sandbox."
        return reason, "sandbox"
    if b"singleton" in log or b"profile appears to be in use" in log:
        return "The browser profile is in use. Close other browser windows and try again.", "error"
    if b"error while loading shared libraries" in log:
        return "Debian is missing a browser library. Repair the package in Linux and try again.", "error"
    if b"wayland" in log and b"platform failed to initialize" in log:
        return "The browser could not connect to the Wayland desktop.", "error"
    if any(key in log for key in GPU_FAILURE):
        return "The browser graphics process could not start.", "gpu"
    return f"The browser stopped during startup (exit {status}).", "error"


def request_browser(browser):
    # Android requires its own confirmation. No guest URI or command crosses.
    path = "/tmp/luminux-brave.request" if browser.family == "brave" else "/tmp/luminux-browser.request"
    fd = os.open(path,
                 os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size or info.st_nlink != 1:
            raise OSError("Invalid request")
    finally:
        os.close(fd)


def prompt(browser_id, reason, can_retry, route):
    browser = BROWSERS[browser_id]
    from PyQt6.QtCore import QTimer, Qt
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
    qt = QApplication.instance() or QApplication(["luminux-chromium"])
    qt.setDesktopFileName(browser_id)
    qt.setWindowIcon(QIcon.fromTheme(browser_id))
    dialog = QDialog()
    dialog.setWindowTitle(browser.label)
    dialog.setFixedWidth(536)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(24, 20, 24, 22)
    box.setSpacing(14)

    def paragraph(value, style=""):
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setStyleSheet(style or "font-size: 14px")
        box.addWidget(label)

    paragraph(browser.label + " couldn’t open", "font-size: 21px; font-weight: 600")
    android = "Brave on Android" if browser.family == "brave" else "Android browser"
    paragraph(reason + " You can open your phone’s browser separately. No address will be sent.")
    buttons = QHBoxLayout()
    offer_kvm = can_retry and kvm_available()
    if offer_kvm:
        paragraph("Open Chromium in a temporary KVM guest. Your desktop profile and files stay in Cutefish.")
    elif can_retry:
        paragraph("Opening once without the sandbox puts your Linux files and Luminux data at risk from malicious pages. "
                  "Use only trusted content. A temporary profile won’t protect your files.",
                  "color: #912f12; background: #ffede3; padding: 13px; border-radius: 12px; font-size: 14px")
        if route == "vulkan":
            paragraph("This session also has access to the graphics device.")
    box.addLayout(buttons)

    def action(title, result, color):
        button = QPushButton(title)
        button.setAutoDefault(False)
        button.setStyleSheet(f"QPushButton {{ color: {color}; background: #edf1fb; border-radius: 16px;"
                             "font-weight: 600; padding: 9px 14px; } QPushButton:disabled { color: #777; }"
                             "QPushButton:focus { border: 1px solid #297bef; }")
        button.clicked.connect(lambda: dialog.done(result))
        buttons.addWidget(button)
        return button

    cancel = action("Close", 0, "#334259")
    cancel.setDefault(True)
    cancel.setFocus()
    buttons.addStretch()
    if offer_kvm:
        action("KVM browser", 3, "#105ac5")
    elif can_retry:
        once = action("Open once without sandbox", 2, "#993011")
        once.setEnabled(False)
        QTimer.singleShot(1200, lambda: once.setEnabled(True))
    action(android, 1, "#105ac5")
    return dialog.exec()


CHECK_PAGE = r"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'">
<title>Temporary session</title>
<style>
body{font:16px/1.4 sans-serif;background:#edf3ff;color:#26384f;margin:3vh 5vw}
main{background:white;border-radius:24px;padding:20px 26px;max-width:680px;margin:auto}
h1{font-size:24px;margin:0 0 4px}b{color:#9b351a}small{color:#135cc3;font-weight:bold}
label{display:block;margin:12px 0 4px;font-weight:bold}
input,button{font:inherit;min-height:48px;border-radius:12px;padding:8px 16px}
input{box-sizing:border-box;width:100%;background:#e6f4f1;border:1px solid #137763;color:#16342f}
input::placeholder{color:#425c56}
#gpu{margin:12px 0 8px;padding:10px 14px;border-radius:12px;white-space:pre-line;overflow-wrap:anywhere}
#gpu.ready{background:#f2f6fc}
section{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
button{cursor:pointer;background:#135cc3;color:white;border:0;font-weight:bold}
#retry{background:#edf3ff;color:#164a92}
button:focus-visible,input:focus{outline:3px solid #135cc3;outline-offset:2px}
footer{margin-top:12px;font-size:14px}
</style>
<main><small>LUMINUX · BROWSER_NAME ARM64</small><h1>Temporary session</h1>
<b>The browser sandbox is off.</b> Only open trusted content. Avoid signing in or entering private information.
<label for="keyboard">Type to test the keyboard</label>
<input id="keyboard" type="text" maxlength="64" autocomplete="off" autocapitalize="off" spellcheck="false"
       placeholder="Tap here and type a few letters">
<div id="gpu" role="status">Checking WebGL…</div>
<section><button id="copy" disabled>Copy results</button><button id="retry">Test again</button>
<span id="notice" role="status"></span></section>
<footer>Close all windows to delete the temporary profile. The next launch will try the sandbox again.</footer></main>
<script>
// Use only recognized driver labels. Never export a raw driver string or typed text.
function rendererLabel(gl){
  const ext=gl.getExtension("WEBGL_debug_renderer_info");
  const name=ext && gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
  if(!name) return "Renderer hidden";
  if(/swiftshader|llvmpipe|softpipe|swrast|lavapipe|software|microsoft basic render|\bwarp\b/i.test(name))
    return "Software rendering";
  const device=/xclipse/i.test(name) ? "Xclipse" : /adreno|turnip/i.test(name) ? "Adreno" : "";
  if(!device) return "Hardware unconfirmed";
  return device+" reported"+(/vulkan/i.test(name) ? " · Vulkan" : "");
}

function check(version){
  const canvas=document.createElement("canvas");
  canvas.width=canvas.height=4;
  const gl=canvas.getContext(version===2 ? "webgl2" : "webgl",{antialias:false});
  if(!gl) return "Unavailable";
  try {
    // Exercise a real shader draw. Check both the triangle and untouched background.
    const program=gl.createProgram();
    function attach(type,source){
      const shader=gl.createShader(type);
      gl.shaderSource(shader,(version===2 ? "#version 300 es\n" : "")+source);
      gl.compileShader(shader);
      gl.attachShader(program,shader);
    }
    attach(gl.VERTEX_SHADER,(version===2 ? "in" : "attribute")+
      " vec2 p; void main(){gl_Position=vec4(p,0.0,1.0);}");
    attach(gl.FRAGMENT_SHADER,"precision mediump float; "+
      (version===2 ? "out vec4 result; void main(){result" : "void main(){gl_FragColor")+
      "=vec4(1.0,0.0,1.0,1.0);}");
    gl.linkProgram(program);
    if(!gl.getProgramParameter(program,gl.LINK_STATUS)) return "Shader setup failed";
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1]),gl.STATIC_DRAW);
    const p=gl.getAttribLocation(program,"p");
    gl.enableVertexAttribArray(p);
    gl.vertexAttribPointer(p,2,gl.FLOAT,false,0,0);
    gl.clearColor(0,0,0,1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.TRIANGLES,0,3);
    const pixels=new Uint8Array(4*4*4);
    gl.readPixels(0,0,4,4,gl.RGBA,gl.UNSIGNED_BYTE,pixels);
    if(gl.isContextLost() || gl.getError() || pixels[0]<253 || pixels[1]>2 || pixels[2]<253 ||
       pixels[3]<253 || pixels[60]>2 || pixels[61]>2 || pixels[62]>2 || pixels[63]<253)
      return "Pixel check failed";
    return "Draw passed · "+rendererLabel(gl);
  } finally {
    gl.getExtension("WEBGL_lose_context")?.loseContext();
  }
}

const gpu=document.getElementById("gpu"),copy=document.getElementById("copy"),notice=document.getElementById("notice");
let results;
function test(){
  notice.textContent="";
  results=[1,2].map(version=>{
    const label="WebGL "+version+" · ";
    try { return label+check(version); } catch { return label+"Check failed"; }
  }).join("\n");
  gpu.textContent=results;
  gpu.className="ready";
  copy.disabled=false;
}
copy.onclick=async ()=>{
  try {
    await navigator.clipboard.writeText("Luminux · BROWSER_NAME ARM64 · Temporary · Sandbox off\n"+results);
    notice.textContent="Copied to the Linux clipboard.";
  } catch { notice.textContent="Copy unavailable. Take a screenshot."; }
};
document.getElementById("retry").onclick=test;
test();
</script></html>"""


def temporary(browser, route):
    # A new empty profile on every approval. No links, session state,
    # profile flags, extensions or accounts are copied into it.
    with tempfile.TemporaryDirectory(prefix="luminux-once-", dir="/tmp") as folder:
        env = environment(browser, route == "vulkan")
        env.update(HOME=folder, XDG_CONFIG_HOME=folder + "/config", XDG_CACHE_HOME=folder + "/cache",
                   XDG_DATA_HOME=folder + "/data", TMPDIR=folder)
        page = Path(folder) / "start.html"
        page.write_text(CHECK_PAGE.replace("BROWSER_NAME", browser.label.upper()), encoding="utf-8")
        report(browser, "temporary", route)
        return run(browser, ["--no-sandbox", "--user-data-dir=" + folder + "/profile",
                    "--disable-sync", "--disable-extensions", "--disable-background-networking",
                    "--disable-component-update", "--disable-background-mode",
                    "--disable-breakpad", "--disable-crash-reporter", page.as_uri()], env, route)


def protected_launch(browser, args):
    route = "vulkan" if gpu_candidate() else "software"
    if os.geteuid() == 0 or not arm64(browser.path):
        return f"A non-root desktop and the ARM64 {browser.label} package are required.", "error", route
    report(browser, "normal", route)
    reason, failure = run(browser, args, environment(browser, route == "vulkan"), route)
    if failure == "gpu" and route == "vulkan":
        # Only a GPU startup failure may automatically retry. Keep all
        # browser protections, including the GPU process sandbox.
        route = "retry"
        report(browser, "normal", route)
        reason, failure = run(browser, args, environment(browser, False), route)
    return reason, failure, route


# Use the desktop's MIME association, including the user's existing choice.
# Chromium-based packages must still pass through our protected launcher.
OTHER_BROWSERS = {"firefox-esr": ("Firefox ESR", "firefox-esr"), "firefox": ("Firefox", "firefox"),
                  "org.gnome.Epiphany": ("GNOME Web", "epiphany"), "org.kde.falkon": ("Falkon", "falkon")}
ALIASES = {"brave-browser-stable": "brave-browser", "vivaldi": "vivaldi-stable",
           "chromium-browser": "chromium", "epiphany": "org.gnome.Epiphany", "falkon": "org.kde.falkon"}
APPLICATIONS = Path("/usr/share/applications")
WEB_TYPES = ("x-scheme-handler/https", "x-scheme-handler/http", "text/html")


def installed_browsers():
    # Only accept system browser entries, never an AI shim, URL handler or
    # shell command provided in $BROWSER. GIO handles other Debian browsers.
    import configparser
    import shlex
    import shutil
    result = {}
    for path in sorted(APPLICATIONS.glob("*.desktop")):
        name = path.stem
        key = ALIASES.get(name, name)
        if key in BROWSERS:
            if arm64(BROWSERS[key].path):
                result[name] = BROWSERS[key].label
        elif key in OTHER_BROWSERS:
            label, executable = OTHER_BROWSERS[key]
            if os.access("/usr/bin/" + executable, os.X_OK):
                result[name] = label
        else:
            try:
                entry = configparser.ConfigParser(interpolation=None, strict=False)
                entry.read(path, encoding="utf-8")
                app = entry["Desktop Entry"]
                if ("WebBrowser" not in app["Categories"].split(";") or
                        any(t not in app["MimeType"].split(";") for t in WEB_TYPES[:2]) or
                        any(app.getboolean(k, False) for k in ("Hidden", "NoDisplay", "Terminal")) or
                        (app.get("TryExec") and not shutil.which(app["TryExec"]))):
                    continue
                command = shlex.split(app["Exec"])
                if (command and shutil.which(command[0]) and "--no-sandbox" not in command and
                        not any(Path(arg).name in ("xdg-open", "luminux-browser", "luminux-defaults")
                                for arg in command)):
                    result[name] = app["Name"]
            except (OSError, ValueError, KeyError, configparser.Error):
                continue
    return result


def mime(kind, name=None):
    if name:
        try:
            subprocess.run(["/usr/bin/gio", "mime", kind, name + ".desktop"], check=True,
                           timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return ""
    # Asking GIO for its best match also returns an implicit recommendation.
    # Read only explicit user defaults so Ask first remains effective.
    import configparser
    ini = configparser.RawConfigParser(delimiters=("=",), strict=False)
    try:
        config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
        ini.read(config / "mimeapps.list", encoding="utf-8")
        return ini["Default Applications"][kind].split(";")[0].removesuffix(".desktop")
    except (KeyError, configparser.Error, UnicodeError):
        return ""


def default_browser(installed):
    for kind in WEB_TYPES[:2]:
        name = mime(kind)
        if name in installed:
            return name
        if ALIASES.get(name) in installed:
            return ALIASES[name]
    return ""


def kvm_available():
    if os.getenv("LUMINUX_KVM") == "1":
        try:
            import kvm_session
            return kvm_session.installed()
        except (ImportError, OSError):
            pass
    return False


def select_browser(installed, selected, reason="", android=False, first=False):
    from PyQt6.QtWidgets import QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
    from PyQt6.QtCore import Qt
    qt = QApplication.instance() or QApplication(["luminux-browser"])
    qt.setDesktopFileName("luminux-store")
    dialog = QDialog()
    dialog.setWindowTitle("Cutefish browser")
    dialog.setMinimumWidth(456)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(20, 18, 20, 18)
    box.setSpacing(12)
    title = QLabel("Choose a web browser" if first else "Open in another browser" if reason else "Default web browser")
    title.setStyleSheet("font-size: 20px; font-weight: 600")
    box.addWidget(title)
    info = QLabel(reason or "Use this browser for web apps, sign-ins and links in Cutefish.")
    info.setTextFormat(Qt.TextFormat.PlainText)
    info.setWordWrap(True)
    box.addWidget(info)
    choices = QComboBox()
    for name, label in installed.items():
        choices.addItem(label, name)
    if selected in installed:
        choices.setCurrentIndex(choices.findData(selected))
    if installed:
        box.addWidget(choices)
    mode = None
    if not reason and not first and os.getenv("LUMINUX_AI_BROWSER") == "1":
        box.addWidget(QLabel("Supported AI sites and sign-ins"))
        mode = QComboBox()
        for label, value in (("Automatic · use Android if Chromium is blocked", "auto"),
                             ("Ask to open in Android’s browser", "android"),
                             ("Try the Cutefish browser first", "linux")):
            mode.addItem(label, value)
        if kvm_available():
            mode.addItem("KVM browser · temporary Chromium", "kvm")
        mode.setCurrentIndex(max(0, mode.findData(ai_route())))
        box.addWidget(mode)
    if not installed or reason or os.getenv("LUMINUX_PIDS") != "private":
        hint = QLabel("If this kernel blocks Chromium or Brave, try Firefox ESR from the App Store.")
        hint.setWordWrap(True)
        box.addWidget(hint)
    buttons = QHBoxLayout()
    box.addLayout(buttons)

    def action(text, code):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: dialog.done(code))
        buttons.addWidget(button)

    action("Cancel", 0)
    if "firefox-esr" not in installed:
        action("Find Firefox ESR", 2)
    buttons.addStretch()
    if android:
        action("Use Android", 3)
    if installed or mode:
        if first:
            action("Open once", 4)
        action("Always open" if first else "Open" if reason else "Set default", 1)
    while True:
        result = dialog.exec()
        if result == 2:
            try:
                subprocess.Popen(["/tmp/luminux-store", "--search", "firefox-esr"], start_new_session=True)
            except OSError:
                info.setText("Search for Firefox ESR in App Store → Internet.")
                continue
        if result == 3 and android:
            return ":android"
        if first and result == 4:
            return choices.currentData()
        if result != 1:
            return ""
        selected = choices.currentData()
        if mode is not None:
            ai_route(mode.currentData())
        if not installed or (reason and not first) or all(mime(kind, selected) == selected for kind in WEB_TYPES):
            return selected
        info.setText("Couldn’t save all browser settings. Check your Home folder and try again.")


def launch_link(name, target):
    key = ALIASES.get(name, name)
    if key in BROWSERS:
        browser = BROWSERS[key]
        reason, failure, route = protected_launch(browser, [target])
        if reason:
            report(browser, "blocked" if failure == "sandbox" else "failed", route)
        return reason
    if key in OTHER_BROWSERS:
        command = ["/usr/bin/" + OTHER_BROWSERS[key][1], target]
    else:
        command = ["/usr/bin/gio", "launch", str(APPLICATIONS / (name + ".desktop")), target]
    env = environment(BROWSERS["chromium"], False)
    if env.get("WAYLAND_DISPLAY"):
        env["MOZ_ENABLE_WAYLAND"] = "1"
    try:
        result = subprocess.run(command, cwd=Path.home(), env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode == 0:
            return ""
    except OSError:
        pass
    return "The browser could not start. Check its installation or select another browser."


def valid_login(target, *, web=False):
    from urllib.parse import urlsplit
    if len(target) > 32768 or "\\" in target or any(c.isspace() or not c.isprintable() for c in target):
        return False
    try:
        url = urlsplit(target)
        return bool(url.hostname and url.username is None and url.port != 0 and not url.netloc.endswith(":")
                    and (url.scheme == "https" or
                         (url.scheme == "http" and (web or url.hostname in {"localhost", "127.0.0.1", "::1"}))))
    except ValueError:
        return False


def ai_route(value=None):
    from PyQt6.QtCore import QSettings
    settings = QSettings("Luminux", "Browser")
    if value in ("auto", "android", "linux", "kvm"):
        settings.setValue("aiRoute", value)
        settings.sync()
    return settings.value("aiRoute", "auto")


# The host validates the complete request again. Never offer arbitrary
# web addresses, callback responses, T3 pairing links or custom app schemes.
AUTH_PAGES = {"https://auth.openai.com/codex/device", "https://github.com/login/device"}
AUTH_ENDPOINTS = {
    "https://auth.openai.com/oauth/authorize", "https://auth.openai.com/api/accounts/authorize",
    "https://claude.com/cai/oauth/authorize", "https://claude.ai/oauth/authorize",
    "https://platform.claude.com/oauth/authorize", "https://console.anthropic.com/oauth/authorize",
    "https://accounts.google.com/o/oauth2/v2/auth", "https://accounts.google.com/o/oauth2/auth",
    "https://github.com/login/oauth/authorize",
}
AUTH_MARKER = Path("/tmp/luminux-auth.request")


def auth_candidate(target):
    from urllib.parse import parse_qsl
    if not target.isascii() or len(target) > 8192 or not valid_login(target) or "#" in target:
        return False
    if target in AUTH_PAGES:
        return True
    local = re.fullmatch(r"http://127[.]0[.]0[.]1:([1-9][0-9]{3,4})/auth/login/launch/[A-Za-z0-9_-]{43}", target)
    if local:
        return 1024 <= int(local[1]) <= 65535
    endpoint, _, query = target.partition("?")
    if endpoint not in AUTH_ENDPOINTS:
        return False
    try:
        entries = parse_qsl(query, strict_parsing=True, keep_blank_values=True, max_num_fields=36)
    except ValueError:
        return False
    args = dict(entries)
    if (len(args) != len(entries) or not args.get("client_id") or not args.get("state")
            or args.get("code_challenge_method") != "S256"
            or not re.fullmatch("[A-Za-z0-9_-]{43}", args.get("code_challenge", ""))
            or args.get("response_type", "code" if endpoint.startswith("https://github.com/") else "") != "code"
            or any(name.lower() in ("token", "access_token", "id_token", "id_token_hint",
                   "code_verifier", "client_secret", "password", "refresh_token") for name in args)
            or ("code" in args and args["code"] != "true")):
        return False
    callback = args.get("redirect_uri", "")
    if callback in ("https://platform.claude.com/oauth/code/callback", "https://console.anthropic.com/oauth/code/callback"):
        return endpoint.startswith(("https://claude.", "https://platform.claude.com/", "https://console.anthropic.com/"))
    match = re.fullmatch(r"http://(?:localhost|127[.]0[.]0[.]1|\[::1\]):([1-9][0-9]{3,4})(?:/|/auth/callback|/callback|/oauth2callback)?", callback)
    return bool(match and 1024 <= int(match[1]) <= 65535)


def request_auth(target):
    # Android consumes the private, one-use file on CLOSE_WRITE only after
    # validating the provider and redirect. No URL goes into status or logs.
    if not auth_candidate(target):
        return False
    created = None
    try:
        fd = os.open(AUTH_MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as stream:
            created = os.fstat(fd)
            if not stat.S_ISREG(created.st_mode) or created.st_nlink != 1:
                return False
            if stat.S_IMODE(created.st_mode) != 0o600:
                os.fchmod(fd, 0o600)
            stream.write(target.encode("ascii"))
        for _ in range(60):
            try:
                if not os.path.samestat(created, AUTH_MARKER.lstat()):
                    return False
            except FileNotFoundError:
                return True
            time.sleep(.05)
        return False
    except OSError:
        return False
    finally:
        if created is not None:
            try:
                if os.path.samestat(created, AUTH_MARKER.lstat()):
                    AUTH_MARKER.unlink()
            except OSError:
                pass


def route_link(target, chat=""):
    installed = installed_browsers()
    selected = default_browser(installed)
    auth = not chat and os.getenv("LUMINUX_AI_BROWSER") == "1" and auth_candidate(target)
    mobile = bool(chat or auth)
    if mobile and os.getenv("LUMINUX_AI_BROWSER") == "1":
        mode = ai_route()
        if mode == "kvm" and kvm_available() and target.startswith("https://"):
            import kvm_session
            if kvm_session.launch(target):
                return 0
            selected = select_browser(installed, selected, "KVM could not start. Choose another browser.", True)
            mode = "linux"
        blocked = os.getenv("LUMINUX_PIDS") != "private" or os.getenv("LUMINUX_BROWSER_NS") == "unavailable"
        if mode == "android" or (mode != "linux" and blocked and
                (not selected or ALIASES.get(selected, selected) in BROWSERS)):
            selected = ":android"
    if not selected:
        selected = select_browser(installed, "", "Choose an installed browser to open web links.",
                                  mobile, first=True)
    while True:
        if not selected:
            return 1
        if selected == ":android":
            if auth:
                if request_auth(target):
                    return 0
                selected = select_browser(installed, default_browser(installed),
                    "The login request wasn’t accepted. Keep Luminux in front, close other prompts and try again, "
                    "or choose an installed browser or a device code.", True)
                continue
            if not chat:
                return 1
            from coding_tools import Problem, request_chat
            try:
                request_chat(chat)
                return 0
            except (OSError, Problem):
                return 1
        reason = launch_link(selected, target) if selected else "Choose an installed Linux browser to continue."
        if not reason:
            return 0
        # Never retry a sign-in in a temporary session.
        alternate = next((n for n in ("firefox-esr", "firefox", *installed)
                          if n in installed and n != selected), selected)
        selected = select_browser(installed, alternate, reason, mobile)


def _oauth_fields(query):
    import re
    from urllib.parse import parse_qsl
    if ";" in query or re.search(r"%(?![0-9A-Fa-f]{2})", query):
        raise ValueError
    fields = {}
    for key, value in parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                                errors="strict", max_num_fields=64):
        if not key or key.lower() in fields or not key.isprintable() or not value.isprintable():
            raise ValueError
        if key.lower() in ("code", "state", "redirect_uri") and key != key.lower():
            raise ValueError
        fields[key.lower()] = value
    return fields


def recovery_request(target):
    """Keep only the exact local redirect and a digest of this attempt's OAuth state."""
    import hashlib
    import re
    from urllib.parse import urlsplit
    if not target.startswith("https://") or "#" in target or not valid_login(target):
        return None
    try:
        fields = _oauth_fields(urlsplit(target).query)
        redirect, state = fields["redirect_uri"], fields["state"]
        local = re.fullmatch(r"http://(127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{3,4})(/[A-Za-z0-9._~/-]*)?", redirect)
        if not local or not state.strip() or not 1024 <= int(local[2]) <= 65535:
            return None
        path = local[3] or "/"
        if "//" in path or any(part in (".", "..") for part in path.split("/")):
            return None
        return local[1], int(local[2]), path, hashlib.sha256(state.encode()).digest()
    except (KeyError, ValueError):
        return None


def _recovery_path(expected, pasted):
    import hashlib
    import hmac
    host, port, path, digest = expected
    if not pasted.isascii() or "#" in pasted or not valid_login(pasted):
        return None
    endpoint, _, query = pasted.partition("?")
    if endpoint != f"http://{host}:{port}{path}":
        return None
    try:
        fields = _oauth_fields(query)
        if not fields.get("code", "").strip() or "error" in fields or any(
                key.endswith("_token") or key in ("token", "redirect_uri") for key in fields):
            return None
        if hmac.compare_digest(digest, hashlib.sha256(fields["state"].encode()).digest()):
            return path + "?" + query
    except (KeyError, ValueError):
        pass
    return None


def _send_local_return(expected, resource, deadline):
    # Direct numeric connection. Never consult browser proxies, follow redirects,
    # read a response body or try another address after a possible delivery.
    import http.client
    host, port, _, _ = expected
    if host not in ("127.0.0.1", "[::1]", "localhost") or not 1024 <= port <= 65535:
        return False
    addresses = ("127.0.0.1", "::1") if host == "localhost" else (host.strip("[]"),)
    for address in addresses:
        if time.monotonic() >= deadline:
            return False
        conn = http.client.HTTPConnection(address, port, timeout=2)
        try:
            try:
                conn.connect()
            except OSError:
                continue
            if time.monotonic() >= deadline:
                return False
            conn.request("GET", resource, headers={"Host": f"{host}:{port}", "Connection": "close",
                                                   "Cache-Control": "no-store"})
            with conn.getresponse() as reply:
                return 200 <= reply.status < 400
        except (OSError, http.client.HTTPException, ValueError):
            return False
        finally:
            conn.close()
    return False


def recovery_window(target):
    """Optional single-use recovery in a detached child. No automatic clipboard access."""
    from PyQt6.QtCore import QTimer, Qt
    from PyQt6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout
    import queue
    import threading
    expected = recovery_request(target)
    del target
    if not expected:
        return
    deadline = time.monotonic() + 180
    app = QApplication.instance() or QApplication(["luminux-browser"])
    dialog = QDialog()
    dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    dialog.setWindowTitle(f"Sign-in help · {expected[0]}:{expected[1]}")
    dialog.setFixedWidth(420)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    note = QLabel("Finish signing in with your browser. If it says you signed in, close this window. "
                  "Only recover if the browser couldn’t reach the local address and the app is still waiting.")
    note.setWordWrap(True)
    layout.addWidget(note)
    address = QLineEdit()
    address.setPlaceholderText("Paste the failed local address")
    address.setEchoMode(QLineEdit.EchoMode.Password)
    address.setInputMethodHints(Qt.InputMethodHint.ImhSensitiveData | Qt.InputMethodHint.ImhNoPredictiveText)
    address.setAcceptDrops(False)
    address.setMaxLength(32769)  # Truncation must still exceed valid_login's limit.
    address.hide()
    layout.addWidget(address)
    row = QHBoxLayout()
    layout.addLayout(row)
    close = QPushButton("Close")
    close.clicked.connect(dialog.reject)
    close.setDefault(True)
    row.addWidget(close)
    row.addStretch()
    recover = QPushButton("Browser couldn’t connect")
    recover.setAutoDefault(False)
    row.addWidget(recover)
    result = queue.SimpleQueue()
    timer = QTimer(dialog)

    def check():
        if time.monotonic() >= deadline:
            dialog.reject()
        elif not result.empty():
            note.setText("Local app responded. Check sign-in in the app." if result.get() else
                         "Delivery unconfirmed. Check the app. If needed, start a fresh sign-in.")

    def submit():
        if time.monotonic() >= deadline:
            dialog.reject()
            return
        if address.isHidden():
            note.setText("Copy the full local address from the failed browser tab. Paste it here only "
                         "for the sign-in you just started. Keep it private. This expires after three minutes.")
            address.show()
            address.setFocus()
            recover.setText("Send once to local app")
            return
        resource = _recovery_path(expected, address.text())
        address.setText("")
        if resource is None:
            note.setText("This address doesn’t match the waiting sign-in. Check the failed browser tab.")
            return
        recover.setEnabled(False)
        recover.hide()
        address.hide()
        note.setText("Sending to the local app…")
        threading.Thread(target=lambda: result.put(_send_local_return(expected, resource, deadline)),
                         daemon=True).start()

    recover.clicked.connect(submit)
    timer.timeout.connect(check)
    timer.start(250)
    dialog.exec()
    timer.stop()
    address.setText("")


def login(target):
    # A provider may be waiting for xdg-open to return before handling the
    # callback. Detach before opening any window and release its output pipes.
    try:
        if os.fork():
            return 0
        os.setsid()
        with open(os.devnull, "r+b") as stream:
            for fd in range(3):
                os.dup2(stream.fileno(), fd)
        os.chdir(Path.home())
    except OSError:
        return 1
    if (os.getenv("LUMINUX_AI_BROWSER") == "1" and auth_candidate(target) and recovery_request(target)
            and not (kvm_available() and ai_route() == "kvm")):
        # Keep a short-lived recovery window available in Cutefish while the
        # provider owns its real listener. No second URL on a command line.
        try:
            helper = subprocess.Popen([sys.executable, "/tmp/luminux-browser", "--recovery"],
                                      stdin=subprocess.PIPE, start_new_session=True)
            with helper.stdin:
                helper.stdin.write(target.encode("ascii"))
        except OSError:
            pass
    os._exit(route_link(target))


def ai_action(args):
    if os.geteuid() == 0:
        return 64
    if os.environ.get("XDG_RUNTIME_DIR") and "LuminuxAI" in os.getenv("XDG_CURRENT_DESKTOP", "").split(":"):
        from coding_tools import browser_environment
        browser_environment(os.environ, enable=False)
    for key in list(os.environ):
        if key in ("BROWSER", "LD_PRELOAD", "LD_LIBRARY_PATH", "QTWEBENGINE_DISABLE_SANDBOX",
                   "QTWEBENGINE_CHROMIUM_FLAGS") or (key.startswith("MOZ_DISABLE_") and "SANDBOX" in key):
            os.environ.pop(key)
    if args == ["--choose"]:
        installed = installed_browsers()
        select_browser(installed, default_browser(installed))
        return 0
    if len(args) != 2:
        return 64
    action, target = args
    if action == "--web" and valid_login(target, web=True):
        if os.getenv("LUMINUX_AI_BROWSER") == "1" and auth_candidate(target):
            return login(target)
        return route_link(target)
    if action == "--login" and valid_login(target):
        return login(target)
    if action == "--t3":
        from coding_t3 import valid_browser_target
        if valid_browser_target(target):
            return route_link(target)
    if action == "--ai":
        from coding_tools import CHAT_URLS
        if target in CHAT_URLS:
            return route_link(CHAT_URLS[target], target)
    return 64


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    args = sys.argv[1:]
    if args == ["--recovery"]:
        if os.geteuid() == 0 or os.getenv("LUMINUX_AI_BROWSER") != "1":
            return 64
        target = sys.stdin.buffer.read(8193).decode("ascii", "replace")
        if not auth_candidate(target):
            return 64
        recovery_window(target)
        return 0
    if any(arg.partition("=")[0] in ("--choose", "--login", "--t3", "--ai", "--web") for arg in args):
        return ai_action(args)
    browser_id = "chromium"
    if args and args[0].startswith("--browser="):
        browser_id = args.pop(0).partition("=")[2]
    if browser_id not in BROWSERS:
        return 64
    browser = BROWSERS[browser_id]
    reason, failure, route = protected_launch(browser, standard_args(args))
    while reason:
        blocked = failure == "sandbox"
        report(browser, "blocked" if blocked else "failed", route)
        print("Luminux", browser.label, reason, file=sys.stderr, flush=True)
        choice = prompt(browser_id, reason, blocked, route)
        if choice == 3 and blocked and kvm_available():
            import kvm_session
            target = next((arg for arg in args if arg.startswith("https://") and valid_login(arg)), "")
            return 0 if kvm_session.launch(target) else 1
        if choice == 1:
            try:
                request_browser(browser)
                report(browser, "android", route)
                return 0
            except OSError:
                return 1
        if choice != 2 or not blocked:
            return 1
        try:
            reason, _ = temporary(browser, route)
        except OSError:
            reason = "Couldn’t create or clean up the temporary profile. End the session and check storage."
        failure = "error"
    return 0


if __name__ == "__main__":
    sys.exit(main())
