#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cutefish Wayland launcher for installed ARM64 Chromium-family browsers."""
import os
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
    if can_retry:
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
    if can_retry:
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


def open_chat(key):
    # The session launcher is staged alongside the Store. Never import a
    # guest module as root or accept a URL or browser options from a shortcut.
    if os.geteuid() == 0:
        return 64
    try:
        from coding_tools import CHAT_URLS, Problem, request_chat
    except ImportError:
        return 1
    if key not in CHAT_URLS:
        return 64
    browser = BROWSERS["chromium"]
    if os.getenv("LUMINUX_PIDS") == "private" and os.getenv("LUMINUX_BROWSER_NS") == "ready":
        reason, failure, route = protected_launch(browser, [
            "--app=" + CHAT_URLS[key], "--class=luminux-coding-" + key])
        if not reason:
            return 0
        report(browser, "blocked" if failure == "sandbox" else "failed", route)
    # Account sign-in must never enter the temporary browser flow. Android
    # confirms the fixed service independently and receives no guest URL.
    try:
        request_chat(key)
    except (OSError, Problem):
        return 1
    return 0


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    args = sys.argv[1:]
    if any(arg == "--ai" or arg.startswith("--ai=") for arg in args):
        return open_chat(args[1]) if len(args) == 2 and args[0] == "--ai" else 64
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
