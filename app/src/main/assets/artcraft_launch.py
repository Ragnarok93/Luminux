#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Select a verified editor or keep the installed publisher command."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import runpy
import selectors
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve()
RELEASES = runpy.run_path(str(HERE.with_name("artcraft.py")))["RELEASES"]
BIN = Path("/tmp/luminux-bin")
ICD = Path("/tmp/guest-vk.json")
STATUS = Path("/tmp/artcraft.status")
RUNTIME = Path("/tmp/w")
DRIVERS = ("xclipse", "adreno")
BUILDS = Path("/opt/luminux-artcraft")
POLICY = HERE.with_name("menu_integration.py")
DELIVERY = HERE.with_name("artcraft_delivery.py")
# Signed APK pins for Android-owned guests. A receipt in writable /opt alone
# cannot authorize an editor. Only reviewed builds belong in this table.
PRIVATE_PINS = {}


def editor(key, env):
    """Prefer a trusted, version-matched guest build only inside Cutefish.

    The package worker owns /opt. Never source a user-writable manifest or
    execute an application from a path supplied by a launcher or a document.
    """
    env.pop("LUMINUX_ARTCRAFT_MENU", None)
    env.pop("LUMINUX_ARTCRAFT_KEY", None)
    publisher = "/usr/bin/" + key
    if env.get("WAYLAND_DISPLAY") != "cutefish-0":
        return publisher
    delivery = DELIVERY
    if delivery.is_file():
        # Keep startup offline. A first launch during migration uses the
        # original package until the authenticated download is complete.
        try:
            api = runpy.run_path(str(delivery))
            with contextlib.suppress(*api["ERRORS"]):
                managed = api["choose"](key)
                if managed:
                    return configure(key, env, managed)
            if api["allowed"](key):
                subprocess.Popen(["/usr/bin/python3", "-I", delivery, key],
                                 start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                progress = api["ROOT"] / key / "progress.json"
                message = "Checking for a verified editor. Reopen when ready in App Integration."
                with contextlib.suppress(*api["ERRORS"]):
                    state = json.loads(api["read"](progress))
                    if "ready" not in state["message"] and time.time() - state["time"] < 3600:
                        message = state["message"][:180]
                notify(key, "Opening the publisher build. " + message)
        except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError):
            pass
        return publisher
    # Private diagnostic builds are available only in source-test guests.
    release = RELEASES[key]
    version = release.version + "-1"
    directory = BUILDS / key / version
    candidate = directory / key
    receipt = directory / "verified.json"
    if env.get("WAYLAND_DISPLAY") != "cutefish-0" or not receipt.is_file():
        return publisher
    try:
        pin = PRIVATE_PINS.get((key, version))
        for entry in (BUILDS.parent, BUILDS, directory.parent, directory, candidate, receipt):
            info = entry.lstat()
            if entry.is_symlink() or info.st_mode & 0o022:
                return publisher
            if info.st_uid != 0 and (not pin or info.st_uid != os.getuid()):
                return publisher
        # Permit a larger diagnostic build only with an independent hash pin.
        limit = 2**31 if pin else 2**30
        if (not candidate.is_file() or not os.access(candidate, os.X_OK)
                or receipt.stat().st_size > 2048 or not 20 <= candidate.stat().st_size <= limit):
            return publisher
        allowed = subprocess.run(["/usr/bin/python3", "-I", str(POLICY), "allowed",
                                  f"ai.storyteller.{key}.desktop"], timeout=3, check=False)
        if allowed.returncode:
            return publisher
        state = subprocess.check_output(
            ["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Status} ${Architecture} ${Version}", key + ":arm64"],
            text=True, timeout=3)
        if state != "installed arm64 " + version:
            return publisher
        manifest = json.loads(receipt.read_text())
        with candidate.open("rb") as source:
            header = source.read(20)
            if header[:6] != b"\x7fELF\x02\x01" or header[18:] != b"\xb7\x00":
                return publisher
            source.seek(0)
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        if pin and pin != digest:
            return publisher
        if manifest != {"schema": 1, "package": key, "version": version,
                        "publisher": release.sha256, "editor": digest, "protocol": "cutefish-main-menu-v1"}:
            return publisher
    except (OSError, ValueError, subprocess.SubprocessError):
        return publisher
    return configure(key, env, str(candidate))


def configure(key, env, candidate):
    env["LUMINUX_ARTCRAFT_MENU"] = "1"
    env["LUMINUX_ARTCRAFT_KEY"] = hashlib.sha256(key.encode()).hexdigest()
    # These two releases normally resolve their assets relative to /usr/bin.
    # Point only the approved overlay at the publisher's installed resources.
    if key == "vectorcraft":
        env.setdefault("VECTORCRAFT_FONTS_DIR", "/usr/share/vectorcraft/fonts")
    elif key == "pdfcraft":
        env.setdefault("PDFCRAFT_MODELS", "/usr/share/pdfcraft/models")
    return str(candidate)


def sync(commands=BIN, programs=Path("/usr/bin"), entries=Path("/usr/share/applications")):
    """The publisher's desktop entries all use bare Exec names and %f, %F or %U.
    Publish aliases in the desktop's private PATH, never in the package or home.
    """
    if not commands.is_dir():
        return
    for key in RELEASES:
        link = commands / key
        installed = (os.access(programs / key, os.X_OK)
                     and (entries / f"ai.storyteller.{key}.desktop").is_file())
        if installed:
            with contextlib.suppress(FileExistsError):
                link.symlink_to(HERE)
        else:
            with contextlib.suppress(FileNotFoundError):
                if link.is_symlink() and link.readlink() == HERE:
                    link.unlink()


def graphics_preference(key, env):
    """Check the editors that save an explicit backend and crash recovery alike.

    FilmCraft's low-power/software and EffectCraft's OpenGL settings can be
    deliberate. Only use a backend override with a new or automatic profile.
    Never rewrite a preference, wait for a FIFO or parse an unbounded file.
    """
    if key == "filmcraft":
        variable, fallback, name = "XDG_DATA_HOME", ".local/share", "graphics-start.json"
    else:
        variable, fallback, name = "XDG_CONFIG_HOME", ".config", "prefs.json"
    root = env.get(variable)
    if not root and env.get("HOME"):
        root = Path(env["HOME"]) / fallback
    if not root or not Path(root).is_absolute():
        return "custom"
    path = Path(root) / key / name
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return "custom"
            data = stream.read(65537)
        if len(data) > 65536:
            return "custom"
        prefs = json.loads(data)
        if not isinstance(prefs, dict):
            return "custom"
        if key == "filmcraft":
            return {"default": "auto", "software": "software"}.get(str(prefs.get("mode")), "custom")
        startup = prefs.get("startup", {})
        return "auto" if isinstance(startup, dict) and startup.get("windowGraphics", "auto") == "auto" else "custom"
    except FileNotFoundError:
        return "auto"
    except (OSError, ValueError, RecursionError):
        return "custom"


def backend_guard(key, gpu):
    # /tmp/w belongs to this desktop session. After an early failure return
    # control to this editor's own recovery, without penalizing other editors.
    return RUNTIME / f"ac-{key}-{gpu}-fallback"


def graphics(key, retry=False, args=()):
    env = os.environ.copy()
    wsi = env.pop("MESA_VK_WSI_DEBUG", None)
    vendor = env.pop("__EGL_VENDOR_LIBRARY_FILENAMES", None)
    manual = (any(arg.startswith("-") for arg in args)
              or any(env.get(k) for k in ("WGPU_BACKEND", "WGPU_ADAPTER_NAME", "WGPU_POWER_PREF"))
              or any(env.get(key.upper() + suffix) for suffix in (
                  "_RENDERER", "_STAGE_RENDERER", "_GPU_BACKEND", "_GPU", "_GPU_ADAPTER",
                  "_GPU_SOFTWARE", "_GPU_WINDOW", "_CPU_CANVAS", "_DATA_DIR", "_CONFIG_DIR")))
    # Use Debian libraries, the existing session bus and Cutefish Files portal.
    # GTK helpers must still be able to show an error if the GPU failed.
    for k in ("LD_LIBRARY_PATH", "LUMINUX_REQUIRE_ZINK", "EGL_PLATFORM", "GALLIUM_DRIVER",
              "MESA_LOADER_DRIVER_OVERRIDE", "LIBGL_KOPPER_DRI2", "LIBGL_ALWAYS_SOFTWARE",
              "D3D_ALWAYS_SOFTWARE", "__EGL_VENDOR_LIBRARY_DIRS",
              "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES"):
        env.pop(k, None)
    native = env.get("WAYLAND_DISPLAY") == "cutefish-0"
    use_zink = native and env.get("LUMINUX_CLIENT_GL") in ("zink", "unverified")
    if native:
        if not env.get("CRAFT_TITLEBAR"):
            env.setdefault(key.upper() + "_TITLEBAR", "system")
        env.update(GDK_BACKEND="wayland", GTK_USE_PORTAL="1")
        if not use_zink:
            env.setdefault("GSK_RENDERER", "cairo")
    gpu = env.get("LUMINUX_ARTCRAFT_GPU")
    if native and not retry and gpu in DRIVERS and key in ("filmcraft", "effectcraft"):
        # FilmCraft needs an actual software adapter in this mode. Exposing
        # only the hardware ICD plus Zink would make that selection fail.
        preference = "custom"
        if key == "filmcraft" and "--graphics" in args:
            index = args.index("--graphics") + 1
            if index < len(args) and args[index] == "software":
                preference = "software"
        elif not manual:
            preference = graphics_preference(key, env)
        if preference == "software":
            gpu = None
        manual = manual or preference != "auto"
    if gpu in DRIVERS and ICD.is_file() and ICD.with_suffix(".so").is_file():
        # Nested Cutefish presents wl_shm, even when the outer compositor
        # imports DMA-BUF. On Xclipse don't import wl_shm as GPU host memory.
        env.update(VK_DRIVER_FILES=str(ICD), VK_ICD_FILENAMES=str(ICD), NODEVICE_SELECT="1",
                   MESA_VK_WSI_DEBUG="sw,noshm" if gpu == "xclipse" else "sw")
        # These editors remember an interrupted startup across sessions, even
        # after a driver change. Request the verified Vulkan route on ordinary
        # launches. Keep PhotoCraft's established behavior for document opens.
        # Keep the requested client route, including the unverified state.
        # A failed window probe must not silently choose a CPU renderer.
        if use_zink:
            env.update(GALLIUM_DRIVER="zink", MESA_LOADER_DRIVER_OVERRIDE="zink", LIBGL_KOPPER_DRI2="true")
            if vendor == "/tmp/luminux-egl.json":
                env["__EGL_VENDOR_LIBRARY_FILENAMES"] = vendor
            # Keep the selected Xclipse presentation path on editor retries.
            if gpu == "xclipse" and wsi in ("noshm", "noshm,linear"):
                env["MESA_VK_WSI_DEBUG"] = wsi
        elif native and env.get("LUMINUX_CLIENT_GL") == "software":
            env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        if retry:
            # Drop only our backend preference. Keep the hardware ICD even
            # when the editor elects to use its OpenGL backend on retry.
            env.update(ZINK_DEBUG="flushsync,noreorder", MESA_SHADER_CACHE_DISABLE="true")
            if env.get("LUMINUX_CLIENT_GL") == "zink":
                if key == "pdfcraft":
                    env["PDFCRAFT_RENDERER"] = "gl"
                elif key == "lightcraft":
                    env["LIGHTCRAFT_GPU_BACKEND"] = "glow"
            return "gpu-retry", env
        prefer = key == "photocraft" or (not args and key in ("filmcraft", "effectcraft", "designcraft"))
        if native and prefer and not manual and not backend_guard(key, gpu).exists():
            env["WGPU_BACKEND"] = "vulkan"
        return "manual" if manual else gpu, env
    if retry or (gpu in DRIVERS and use_zink):
        # A session file disappeared after preflight. Don't start an
        # editor with a different device or let it persist that choice.
        return "gpu-retry" if retry else gpu, None
    # The full desktop already installs Mesa. Keep an unverified hardware ICD
    # out of discovery even if there is no Lavapipe manifest.
    lvp = next(Path("/usr/share/vulkan/icd.d").glob("lvp*.json"), None)
    env.update(LIBGL_ALWAYS_SOFTWARE="1", VK_DRIVER_FILES=str(lvp or "/dev/null"),
               VK_ICD_FILENAMES=str(lvp or "/dev/null"))
    return "manual" if manual else "software", env


def write_status(path, message):
    # Do not record arguments, file paths, environment values or raw stderr.
    with contextlib.suppress(OSError):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            out.write((message + "\n").encode("ascii"))
        os.replace(out.name, path)


def report(key, route, state, code=0, reason="none"):
    write_status(STATUS, f"{key} {route} {state} {code} {reason}")


def filmcraft_fallback(data):
    """FilmCraft 0.21.1 preview can fall back after the window has mapped."""
    tag = b"] filmcraft_ui_egui::app::gpu: "
    if tag not in data:
        return None
    for record in data.splitlines(keepends=True):
        message = record.partition(tag)[2]
        if message.startswith(b"GPU compositor disabled (software rasterizer"):
            return "software"
        if message.startswith(b"GPU compositor disabled (Rgba16Float"):
            return "format"
        if message.startswith((b"GPU compositor disabled (max texture size",
                               b"GPU compositor disabled: frame larger")):
            return "size"
        if message.startswith(b"GPU compositor disabled: compositor panicked"):
            return "panic"
        if message.startswith(b"GPU error, switching to the CPU compositor:"):
            text = message.lower()
            if any(marker in text for marker in (b"out of memory", b"out_of_device_memory",
                                                 b"out_of_host_memory", b"outofmemory")):
                return "memory"
            if b"validation" in text:
                return "validation"
            if message.endswith(b"\n") or len(message) >= 400:
                return "device"
        if message.startswith(b"GPU compositor disabled: device error"):
            return "device"
        if message.startswith(b"GPU compositor failed to initialise"):
            return "init"
    return None


def classify(code, tail):
    if not code:
        return "none"
    text = tail.lower()
    for kind, markers in (
            ("library", (b"error while loading shared libraries", b"cannot open shared object file")),
            ("memory", (b"out of memory", b"out_of_memory", b"memory allocation of", b"cannot allocate memory")),
            ("wayland", (b"wayland connection", b"wayland protocol error", b"failed to connect to wayland")),
            ("graphics", (b"wgpu error", b"wgpu_hal", b"wgpu_core", b"no suitable adapter", b"no compatible adapter",
                          b"no available adapter", b"graphics driver", b"vk_error_", b"invalidexternalhandle", b"device lost",
                          b"egl_bad", b"egl_not_initialized", b"surface format", b"swapchain", b"surface lost")),
            ("panic", (b"panicked at",))):
        if any(marker in text for marker in markers):
            return kind
    return "signal" if code < 0 else "other"


def notify(key, message):
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["/usr/bin/gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                        "--object-path", "/org/freedesktop/Notifications", "--method",
                        "org.freedesktop.Notifications.Notify", RELEASES[key].name, "0", "ai.storyteller." + key,
                        RELEASES[key].name, message, "[]", "{}", "7000"], timeout=3,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@contextlib.contextmanager
def mapping(pid):
    # Native Cutefish sends one byte when this PID commits its first top-level
    # buffer. A process that merely survived for a few seconds is not proof.
    path = RUNTIME / f"ac-{pid}"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as listener:
        try:
            listener.bind(str(path))
        except OSError:
            yield None
            return
        try:
            yield listener
        finally:
            path.unlink(missing_ok=True)


def monitor(proc, on_map, filmcraft=False):
    tail, mapped = b"", False
    with selectors.DefaultSelector() as events, mapping(proc.pid) as listener:
        if listener:
            events.register(listener, selectors.EVENT_READ)
        events.register(proc.stderr, selectors.EVENT_READ)
        while True:
            done = proc.poll() is not None
            ready = events.select(0 if done else 0.5)
            for event, _ in ready:
                if event.fileobj is listener:
                    if listener.recv(8) == b"M":
                        events.unregister(listener)
                        mapped = True
                        on_map()
                else:
                    # A helper may inherit stderr. Never wait for that helper
                    # after the editor exited, or keep unbounded diagnostic data.
                    data = os.read(event.fd, 16384)
                    if data:
                        if filmcraft:
                            # Join split log writes, keep only the first cause.
                            # An open project must never be restarted on a
                            # compositor error. The editor owns its recovery.
                            fallback = filmcraft_fallback(tail[-512:] + data)
                            if fallback:
                                write_status(STATUS.with_name("filmcraft.status"), fallback)
                                filmcraft = False
                        tail = (tail + data)[-32768:]
                    else:
                        events.unregister(proc.stderr)
            if done:
                break
    return mapped, listener is not None, classify(proc.returncode, tail)


def launch(key, args):
    previous = (0, "none")
    for retry in (False, True):
        route, env = graphics(key, retry, args)
        if env is None:
            report(key, route, "failed", 1, "graphics")
            notify(key, "GPU driver unavailable. Save your work and restart the desktop.")
            return 1
        report(key, route, "starting", *previous)
        start = time.monotonic()
        try:
            program = editor(key, env)
            try:
                child = subprocess.Popen([program, *args], env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except OSError:
                # exec failed before the editor could see any document.
                if not env.pop("LUMINUX_ARTCRAFT_MENU", None):
                    raise
                # Restore the user's resource paths for the publisher retry.
                _, env = graphics(key, retry, args)
                if env is None:
                    raise
                env.pop("LUMINUX_ARTCRAFT_MENU", None)
                env.pop("LUMINUX_ARTCRAFT_KEY", None)
                child = subprocess.Popen(["/usr/bin/" + key, *args], env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError:
            report(key, route, "failed", 127, "library")
            notify(key, "Could not start the installed program. Check the package in the App Store.")
            return 127
        with child:
            mapped, observed, reason = monitor(child, lambda: report(key, route, "mapped", *previous),
                                               key == "filmcraft")
        code = child.returncode
        if not code:
            report(key, route, "exited")
            return 0
        # A failed request, a user close, a memory kill or an already visible
        # session must never reopen a document. One early graphics retry only.
        failed_graphics = (route in DRIVERS and not args and env.get("WAYLAND_DISPLAY") == "cutefish-0"
                           and observed and not mapped
                           and (reason == "graphics" or (reason == "signal" and code in (-signal.SIGSEGV, -signal.SIGABRT)))
                           and code not in (-signal.SIGKILL, -signal.SIGTERM, -signal.SIGINT))
        # An editor may wait for its error dialog to be dismissed. Release
        # the override even if it is now too late for an automatic retry.
        if failed_graphics and env.get("WGPU_BACKEND") == "vulkan":
            with contextlib.suppress(OSError):
                backend_guard(key, route).touch(mode=0o600, exist_ok=False)
        if failed_graphics and time.monotonic() - start < 30:
            previous = code, reason
            notify(key, "Startup failed. Retrying once on the GPU.")
            continue
        report(key, route, "failed", code, reason)
        if code not in (-signal.SIGTERM, -signal.SIGINT):
            notify(key, f"The app stopped (exit {code}). Check the Luminux desktop diagnostics.")
        return code if code > 0 else 128 - code


if __name__ == "__main__":
    name = Path(sys.argv[0]).name
    if name == HERE.name and sys.argv[1:] == ["--sync"]:
        sync()
    elif name in RELEASES:
        sys.exit(launch(name, sys.argv[1:]))
    else:
        sys.exit(64)
