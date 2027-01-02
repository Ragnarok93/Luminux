#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish Wayland browser launcher and desktop web link routing."""
import json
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
# Permit GPU compositing as well as WebGL. Chromium still controls capability
# checks and blocklists. Do not replace a failed hardware ANGLE context with SwiftShader.
ANGLE = ["--use-gl=angle", "--use-angle=vulkan", "--disable-software-rasterizer"]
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
    wsi = env.pop("MESA_VK_WSI_DEBUG", None)
    vendor = env.pop("__EGL_VENDOR_LIBRARY_FILENAMES", None)
    for key in ("LD_LIBRARY_PATH", "GALLIUM_DRIVER", "MESA_LOADER_DRIVER_OVERRIDE", "VK_DRIVER_FILES",
                "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES", "LUMINUX_REQUIRE_ZINK", "NODEVICE_SELECT",
                "LIBGL_KOPPER_DRI2", "LIBGL_ALWAYS_SOFTWARE", "D3D_ALWAYS_SOFTWARE", "EGL_PLATFORM",
                "__EGL_VENDOR_LIBRARY_DIRS",
                "CHROME_DEVEL_SANDBOX", "CHROME_VERSION_EXTRA", "CHROME_USER_DATA_DIR", "CHROME_CONFIG_HOME"):
        env.pop(key, None)
    if browser.channel:
        env["CHROME_VERSION_EXTRA"] = browser.channel
    if accelerated:
        env.update(NODEVICE_SELECT="1",
                   VK_DRIVER_FILES="/tmp/guest-vk.json", VK_ICD_FILENAMES="/tmp/guest-vk.json")
        if env.get("WAYLAND_DISPLAY") == "cutefish-0":
            if vendor == "/tmp/luminux-egl.json":
                env["__EGL_VENDOR_LIBRARY_FILENAMES"] = vendor
            if env.get("LUMINUX_BROWSER_GPU") == "xclipse":
                env["MESA_VK_WSI_DEBUG"] = wsi if wsi in ("noshm", "noshm,linear") else "sw,noshm"
            else:
                env["MESA_VK_WSI_DEBUG"] = "sw"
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
    # threads. Require a protected GPU process on supported builds.
    # Only start the sandbox early in software mode. A real Vulkan device
    # must first be opened against the guest's session-local ICD.
    protection = ["--gpu-sandbox-failures-fatal"]
    if route != "vulkan":
        protection.append("--gpu-sandbox-start-early")
    return protection + flags


def _frame_default(raw):
    """Insert Chromium's native frame preference without reserializing the profile."""
    prefs = json.loads(raw)
    if not isinstance(prefs, dict):
        return None
    browser = prefs.get("browser", {})
    if not isinstance(browser, dict) or "custom_chrome_frame" in browser:
        return None
    if "browser" in prefs:
        section = re.search(r'"browser"\s*:\s*\{', raw)
        if not section:
            return None
        pos = section.end()
        entry = '"custom_chrome_frame":false' + (',' if browser else '')
    else:
        pos = raw.index('{') + 1
        entry = '"browser":{"custom_chrome_frame":false}' + (',' if prefs else '')
    changed = raw[:pos] + entry + raw[pos:]
    # Reject an ambiguous nested "browser" object. All other bytes, including
    # Chromium's escaped values and large integers, stay exactly as written.
    prefs.setdefault("browser", {})["custom_chrome_frame"] = False
    return changed if json.loads(changed) == prefs else None


def _seed_frame(profile, lock):
    path = profile / "Preferences"
    if os.path.lexists(lock) or profile.is_symlink() or profile.stat().st_uid != os.geteuid():
        return
    try:
        original = path.lstat()
    except FileNotFoundError:
        original = None
    if original:
        if (not stat.S_ISREG(original.st_mode) or original.st_nlink != 1
                or original.st_uid != os.geteuid() or not original.st_mode & stat.S_IWUSR
                or original.st_size > 8 * 1024 * 1024):
            return
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
            if not os.path.samestat(original, os.fstat(source.fileno())):
                return
            raw = source.read(original.st_size + 1)
        if len(raw) != original.st_size:
            return
        content = _frame_default(raw.decode("utf-8"))
    else:
        content = _frame_default("{}")
    if content is None:
        return
    pending = tempfile.NamedTemporaryFile(dir=profile, delete=False)
    try:
        with pending:
            pending.write(content.encode("utf-8"))
            pending.flush()
            os.fsync(pending.fileno())
        # SingletonLock is normally a dangling symlink. Leave it to Chromium
        # to recover from an unclean exit. Never overwrite a concurrent change.
        if os.path.lexists(lock):
            return
        if original is None:
            # RENAME_NOREPLACE works even when the Android app UID cannot
            # create hard links. Never publish over a concurrent first run.
            import ctypes
            rename = getattr(ctypes.CDLL(None), "renameat2", None)
            if not rename or rename(-100, os.fsencode(pending.name), -100, os.fsencode(path), 1):
                return
        else:
            now = path.lstat()
            if os.path.samestat(original, now) and original.st_ctime_ns == now.st_ctime_ns:
                os.replace(pending.name, path)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def native_frame(browser, env, temporary=None):
    """Opt idle Chromium profiles into xdg-decoration on native Cutefish only."""
    if (env.get("WAYLAND_DISPLAY") != "cutefish-0" or env.get("XDG_CURRENT_DESKTOP") != "Cutefish"
            or env.get("XDG_SESSION_TYPE") != "wayland" or env.get("LUMINUX_CATALOG_INSTALL") != "1"
            or os.geteuid() == 0 or browser.family not in ("chromium", "brave")):
        return
    try:
        root = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        if temporary is not None:
            data = temporary
        elif browser.family == "brave":
            suffix = {"stable": "", "beta": "-Beta", "nightly": "-Nightly"}[browser.channel]
            data = root / "BraveSoftware" / ("Brave-Browser" + suffix)
        else:
            data = root / "chromium"
        lock = data / "SingletonLock"
        if not data.is_absolute() or data.resolve() != data or os.path.lexists(lock):
            return
        data.mkdir(parents=True, mode=0o700, exist_ok=True)
        if data.stat().st_uid != os.geteuid():
            return
        default = data / "Default"
        if not (data / "Local State").exists():
            default.mkdir(mode=0o700, exist_ok=True)
        for profile in data.iterdir():
            if profile == default or re.fullmatch(r"Profile [0-9]+", profile.name):
                try:
                    _seed_frame(profile, lock)
                except (OSError, ValueError, RecursionError):
                    continue
    except (OSError, RuntimeError, ValueError):
        # A read-only home or unavailable profile must never block launch.
        return


def run(browser, args, env, route):
    once = "--no-sandbox" in args
    gpu = graphics_args(route, once)
    if route == "vulkan" and env.get("MESA_SHADER_CACHE_DISABLE") == "true":
        gpu = [*gpu, "--disable-gpu-shader-disk-cache"]
    native_frame(browser, env, Path(env["HOME"]) / "profile" if once else None)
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
    paragraph(reason)
    buttons = QHBoxLayout()
    offer_kvm = can_retry and kvm_available()
    if offer_kvm:
        paragraph("Open a sandboxed Chromium window in Cutefish. It shares your Home folder.")
    elif can_retry and os.getenv("LUMINUX_KVM") == "1":
        paragraph("Set up App compatibility in the App Store to use Chromium in Cutefish.")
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
        action("Open Chromium", 3, "#105ac5")
    elif can_retry and os.getenv("LUMINUX_KVM") == "1":
        action("Set up compatibility…", 4, "#105ac5")
    elif can_retry:
        once = action("Open once without sandbox", 2, "#993011")
        once.setEnabled(False)
        QTimer.singleShot(1200, lambda: once.setEnabled(True))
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
    if route != "vulkan" and os.getenv("LUMINUX_BROWSER_GPU") in ("adreno", "xclipse"):
        return "The session GPU driver is missing. Restart the desktop.", "gpu", "vulkan"
    report(browser, "normal", route)
    reason, failure = run(browser, args, environment(browser, route == "vulkan"), route)
    if failure == "gpu" and route == "vulkan":
        # Discard stale shader data for this child only. The second attempt
        # has the same protected GPU process, hardware ICD and presentation mode.
        clean = environment(browser, True)
        clean["MESA_SHADER_CACHE_DISABLE"] = "true"
        reason, failure = run(browser, args, clean, route)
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


def select_browser(installed, selected, reason="", *, first=False):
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
    info = QLabel(reason or "Use this browser for links and sign-ins. Web apps and T3 Code use their own Firefox ESR windows.")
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
    setup = (reason or first) and needs_compatibility(selected) and os.getenv("LUMINUX_KVM") == "1" and not kvm_available()
    if setup or not installed or reason:
        hint = QLabel("Set up App compatibility to use Chromium here, or install Firefox ESR."
                      if setup else "If Chromium cannot open here, try Firefox ESR from the App Store.")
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
    if setup:
        action("Set up compatibility…", 3)
    if installed:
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
        if result == 3 and setup:
            if not open_setup():
                info.setText("Choose App Store → AI → App compatibility…")
                continue
        if first and result == 4:
            return choices.currentData()
        if result != 1:
            return ""
        selected = choices.currentData()
        if not installed or (reason and not first) or all(mime(kind, selected) == selected for kind in WEB_TYPES):
            return selected
        info.setText("Couldn’t save all browser settings. Check your Home folder and try again.")


def open_setup():
    try:
        subprocess.Popen(["/tmp/luminux-store", "--compatibility"], start_new_session=True)
        return True
    except OSError:
        return False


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
    accelerated = gpu_candidate()
    if not accelerated and os.getenv("LUMINUX_BROWSER_GPU") in ("adreno", "xclipse"):
        return "The session GPU driver is missing. Restart the desktop."
    env = environment(BROWSERS["chromium"], accelerated)
    # Browser selection and login redirects also open regular Firefox windows.
    if (accelerated and env.get("WAYLAND_DISPLAY") == "cutefish-0"
            and env.get("LUMINUX_CLIENT_GL") in ("zink", "unverified")):
        env.update(GALLIUM_DRIVER="zink", MESA_LOADER_DRIVER_OVERRIDE="zink", LIBGL_KOPPER_DRI2="true")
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


# Only known authorization endpoints can receive a one-use local callback
# in the compatibility browser. Ordinary web links have no callback rights.
AUTH_PAGES = {"https://auth.openai.com/codex/device", "https://github.com/login/device"}
AUTH_ENDPOINTS = {
    "https://auth.openai.com/oauth/authorize", "https://auth.openai.com/api/accounts/authorize",
    "https://claude.com/cai/oauth/authorize", "https://claude.ai/oauth/authorize",
    "https://platform.claude.com/oauth/authorize", "https://console.anthropic.com/oauth/authorize",
    "https://accounts.google.com/o/oauth2/v2/auth", "https://accounts.google.com/o/oauth2/auth",
    "https://github.com/login/oauth/authorize",
}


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


def needs_compatibility(selected):
    blocked = os.getenv("LUMINUX_PIDS") != "private" or os.getenv("LUMINUX_BROWSER_NS") == "unavailable"
    return blocked and (not selected or ALIASES.get(selected, selected) in BROWSERS)


def route_link(target):
    installed = installed_browsers()
    selected = default_browser(installed)
    # Keep links on the desktop. A blocked Chromium default must never
    # boot a guest or pass a sign-in to a temporary unsandboxed profile.
    if needs_compatibility(selected) and "firefox-esr" in installed:
        selected = "firefox-esr"
    if not selected:
        selected = select_browser(installed, "", "Choose an installed browser to open web links.", first=True)
    while selected:
        reason = launch_link(selected, target)
        if not reason:
            return 0
        # Never retry a sign-in without sandbox protection.
        alternate = next((n for n in ("firefox-esr", "firefox", *installed)
                          if n in installed and n != selected), selected)
        selected = select_browser(installed, alternate, reason)
    return 1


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
    # Use numeric loopback only. Never follow a server-chosen URL, pass on
    # its query, or retry a callback after a possible delivery.
    import http.client
    host, port, _, _ = expected
    if host not in ("127.0.0.1", "[::1]", "localhost") or not 1024 <= port <= 65535:
        return False
    addresses = ("127.0.0.1", "::1") if host == "localhost" else (host.strip("[]"),)
    for address in addresses:
        if time.monotonic() >= deadline:
            return False
        conn = http.client.HTTPConnection(address, port, timeout=8)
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
                delivered = 200 <= reply.status < 400
                location = reply.getheader("Location", "")
                # Codex waits for GET /success before closing its listener.
                # Only signal that fixed endpoint on the original address,
                # regardless of the contents of the response query string.
                finish = (expected[2] == "/auth/callback" and reply.status in (301, 302, 303)
                          and isinstance(location, str) and location.partition("?")[0] in
                          ("/success", f"http://{host}:{port}/success"))
            if not finish:
                return delivered
            conn.close()
            if time.monotonic() >= deadline:
                return False
            conn = http.client.HTTPConnection(address, port, timeout=2)
            conn.request("GET", "/success", headers={"Host": f"{host}:{port}", "Connection": "close",
                                                   "Cache-Control": "no-store"})
            with conn.getresponse() as reply:
                return 200 <= reply.status < 300
        except (OSError, http.client.HTTPException, ValueError):
            return False
        finally:
            conn.close()
    return False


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
    if args == ["--codex"]:
        # The Codex app-server owns the state and the callback. Pass its
        # authorization URL over a pipe, never as a second process argument.
        target = sys.stdin.buffer.read(8193).decode("ascii", "replace")
        if (not auth_candidate(target) or not target.startswith("https://auth.openai.com/") or
                (target not in AUTH_PAGES and not recovery_request(target))):
            return 64
        return login(target)
    if args == ["--choose"]:
        installed = installed_browsers()
        select_browser(installed, default_browser(installed))
        return 0
    if len(args) != 2:
        return 64
    action, target = args
    if action == "--web" and valid_login(target, web=True):
        if auth_candidate(target):
            return login(target)
        return route_link(target)
    if action == "--login" and valid_login(target):
        return login(target)
    if action == "--t3":
        from coding_t3 import browser_target
        if browser_target(target) is not None:
            from coding_firefox import launch
            return launch("t3", target)
    if action == "--ai":
        from coding_tools import CHAT_URLS
        if target in CHAT_URLS:
            from coding_firefox import launch
            return launch(target, CHAT_URLS[target])
    return 64


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    args = sys.argv[1:]
    if any(arg.partition("=")[0] in ("--choose", "--login", "--codex", "--t3", "--ai", "--web") for arg in args):
        return ai_action(args)
    browser_id = "chromium"
    if args and args[0].startswith("--browser="):
        browser_id = args.pop(0).partition("=")[2]
    if browser_id not in BROWSERS:
        return 64
    browser = BROWSERS[browser_id]
    links = standard_args(args)
    reason, failure, route = protected_launch(browser, links)
    while reason:
        blocked = failure == "sandbox"
        report(browser, "blocked" if blocked else "failed", route)
        print("Luminux", browser.label, reason, file=sys.stderr, flush=True)
        choice = prompt(browser_id, reason, blocked, route)
        if choice == 3 and blocked and kvm_available():
            import kvm_session
            target = next((arg for arg in args if arg.startswith("https://") and valid_login(arg)), "")
            return 0 if kvm_session.launch(target) else 1
        if choice == 4 and blocked and os.getenv("LUMINUX_KVM") == "1":
            return 0 if open_setup() else 1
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
