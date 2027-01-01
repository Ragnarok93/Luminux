# SPDX-License-Identifier: GPL-3.0-or-later
"""Additional applications in the disposable native Cutefish ARM64 menu job.

This is a peer of check-wayland.py. Run the clients inside the guest and inject
input only through the test display connection. A mapped window or a successful
keyboard command is never taken as proof of a working global menu.
"""
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import time
import zipfile

CASES = ("settings", "tea", "featherpad", "gnome", "writer", "calc", "firefox")
SANDBOXED = {"chromium": "/usr/lib/chromium/chromium", "codium": "/usr/share/codium/codium"}
ROOT = Path("/tmp/menutest")


def office_document(file, writer):
    """A disposable single-paragraph or single-cell OpenDocument to edit."""
    kind = "text" if writer else "spreadsheet"
    body = ('<text:p>Document</text:p>' if writer else
            '<table:table table:name="Sheet1"><table:table-column/><table:table-row>'
            '<table:table-cell office:value-type="string"><text:p>First cell</text:p></table:table-cell>'
            '</table:table-row></table:table>')
    mime = "application/vnd.oasis.opendocument." + kind
    ns = "urn:oasis:names:tc:opendocument:xmlns:"
    with zipfile.ZipFile(file, "w") as z:
        z.writestr("mimetype", mime)
        z.writestr("META-INF/manifest.xml",
                   f'<manifest:manifest xmlns:manifest="{ns}manifest:1.0" manifest:version="1.2">'
                   f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
                   '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                   '</manifest:manifest>')
        z.writestr("content.xml",
                   f'<office:document-content xmlns:office="{ns}office:1.0" xmlns:text="{ns}text:1.0" '
                   f'xmlns:table="{ns}table:1.0" office:version="1.2"><office:body><office:{kind}>'
                   f'{body}</office:{kind}></office:body></office:document-content>')


def client(name, env):
    if name == "settings":
        # Dedicated preferences allow the actual global switch to be changed
        # without touching the desktop user's saved policy.
        env.update(XDG_CONFIG_HOME=str(ROOT / "config"), XDG_CACHE_HOME=str(ROOT / "cache"))
        return ["/tmp/cutefish-settings", "-m", "integration"]
    # Use the packaged clients' libraries, as in the Geany probe.
    env.pop("LD_LIBRARY_PATH", None)
    if name in SANDBOXED:
        assert env.get("LUMINUX_BROWSER_NS") == "ready" and env.get("LUMINUX_PIDS") == "private"
        assert "ELECTRON_DISABLE_SANDBOX" not in env
    if name == "chromium":
        # Exercise the protected Luminux launcher. Never interact with a
        # sandbox warning. Verify its status and renderer before sending keys.
        page = ROOT / "local.html"
        page.write_text('<title>Menu test</title><h1>Local keyboard test</h1>'
                        '<input autofocus oninput="if (this.value === \'menutestchromium\') '
                        'document.body.style.background = \'#bbefc8\'">')
        env.update(XDG_CONFIG_HOME=str(ROOT / "chrome"), XDG_CACHE_HOME=str(ROOT / "chrome-cache"))
        return ["/tmp/luminux-browser", "--browser=chromium", page.as_uri()]
    if name == "firefox":
        profile = ROOT / "browser"
        profile.mkdir()
        (profile / "user.js").write_text(
            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("browser.aboutwelcome.enabled", false);\n')
        (ROOT / "page.html").write_text("<title>Cutefish Menu Probe</title><h1>Local document</h1>")
        return ["firefox-esr", "--no-remote", "--profile", str(profile), "--offline",
                (ROOT / "page.html").as_uri()]
    if name in ("writer", "calc"):
        env["SAL_USE_VCLPLUGIN"] = "gtk3"
        profile = ROOT / ("office-" + name)
        (profile / "user").mkdir(parents=True)
        (profile / "user/registrymodifications.xcu").write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Misc">'
            '<prop oor:name="ShowTipOfTheDay" oor:op="fuse"><value>false</value></prop>'
            '</item></oor:items>')
        path = ROOT / ("writer.odt" if name == "writer" else "calc.ods")
        office_document(path, name == "writer")
        return ["libreoffice", "-env:UserInstallation=" + profile.as_uri(), "--" + name,
                "--nologo", "--norestore", "--nofirststartwizard", str(path)]
    path = ROOT / (name + ".txt")
    path.write_text("Menu test document.\n")
    if name == "codium":
        data = ROOT / "codium-data"
        (data / "User").mkdir(parents=True)
        (data / "User/settings.json").write_text(json.dumps({
            "workbench.startupEditor": "none", "update.mode": "none", "telemetry.telemetryLevel": "off",
            "extensions.autoCheckUpdates": False, "extensions.autoUpdate": False}))
        return [SANDBOXED[name], "--ozone-platform=wayland", "--disable-gpu",
                "--disable-extensions", "--skip-welcome", "--skip-release-notes", "--new-window",
                "--user-data-dir=" + str(data), "--extensions-dir=" + str(ROOT / "extensions"), str(path)]
    return ["gnome-text-editor" if name == "gnome" else name, str(path)]


def wait_for(condition, seconds, message):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.08)
    raise AssertionError(message)


def guest():
    assert os.geteuid() and os.getenv("WAYLAND_DISPLAY") == "cutefish-0"
    assert (ROOT / "ci-only").is_file() and (Path("/tmp/w/cutefish-0")).is_socket()
    helper = ["/usr/bin/python3", "-I", "/tmp/menu_integration.py"]
    data = subprocess.check_output([*helper, "list"], timeout=40)
    (ROOT / "inventory").write_bytes(data)
    private = os.getenv("LUMINUX_BROWSER_NS") == "ready" and os.getenv("LUMINUX_PIDS") == "private"
    for name in CASES + (tuple(SANDBOXED) if private else ()):
        ready = ROOT / (name + ".start")
        stop = ROOT / (name + ".stop")
        wait_for(lambda: ready.exists() or (ROOT / "abort").exists(), 55, name)
        if (ROOT / "abort").exists():
            break
        env = dict(os.environ, WAYLAND_DEBUG="client")
        log = ROOT / (name + ".trace")
        with log.open("wb") as trace:
            try:
                process = subprocess.Popen(client(name, env), env=env, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=trace, start_new_session=True)
            except OSError as exc:
                (ROOT / (name + ".exit")).write_text("exec-" + str(exc.errno))
                continue
            try:
                deadline = time.monotonic() + 65
                while not stop.exists() and not (ROOT / "abort").exists() and time.monotonic() < deadline:
                    if process.poll() is not None:
                        break
                    time.sleep(.1)
            finally:
                # This is the process group created above, never a user-wide
                # pkill. The editor and its documents are disposable fixtures.
                if process.poll() is None:
                    # LibreOffice can still have a launcher and a separate
                    # editor in this group when the document has been saved.
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=3)
                # Keep a bounded diagnostic on the private guest volume.
                # Do not upload raw Wayland traces with the captures.
                with log.open("rb") as stream:
                    lines = [line[:180] for line in stream.read(512 * 1024).splitlines()
                             if any(key in line.lower() for key in (b"failed", b"error:", b"critical"))]
                (ROOT / (name + ".errors")).write_bytes(b"\n".join(lines[:5]))
                log.unlink(missing_ok=True)
                if name == "settings":
                    subprocess.run([*helper, "sync"], timeout=35, check=True)
                (ROOT / (name + ".exit")).write_text(str(process.returncode))
    (ROOT / "complete").touch()


def renderer_is_sandboxed(binary):
    """Use the same host-side evidence as the ARM64 browser workflow."""
    pids = subprocess.run(["pgrep", "-u", str(os.getuid()), "-f", "^" + binary + " .*--type=renderer"],
                          capture_output=True, text=True).stdout.split()
    for pid in pids:
        try:
            fields = dict(line.split(":", 1) for line in Path("/proc", pid, "status").read_text().splitlines())
            if (len(fields["NSpid"].split()) >= 3 and fields["Seccomp"].strip() == "2"
                    and fields["NoNewPrivs"].strip() == "1"):
                return True
        except (KeyError, ValueError, OSError):
            pass
    return False


def check_apps(tmp, runtime, point, click, frame, type_command, s):
    """Run after Geany has returned keyboard focus to Cutefish Terminal."""
    from PIL import ImageChops

    folder = tmp / ROOT.name
    folder.mkdir(mode=0o700)
    (folder / "ci-only").touch()
    (tmp / "checkapps.py").write_bytes(Path(__file__).read_bytes())
    type_command("python3 /tmp/checkapps.py")
    wait_for((folder / "inventory").exists, 45, "Guest menu inventory unavailable")
    inventory = json.loads((folder / "inventory").read_bytes())
    assert inventory["automatic"], "Geany teardown must restore desktop policy"
    for app in inventory["apps"]:
        if (app["package"] in {"tea", "featherpad", "gnome-text-editor", "geany", "firefox-esr",
                               "libreoffice-writer", "libreoffice-calc", "chromium"}
                or app["id"] in {"cutefish-settings.desktop", "com.visualstudio.CodeOSS.desktop"}):
            print("Menu inventory", runtime, app["id"], app["version"], app["toolkit"], app["status"], flush=True)

    def keys(*codes):
        for pressed, order in ((1, codes), (0, reversed(codes))):
            for code in order:
                s.sendall(struct.pack(">BBHI", 4, pressed, 0, code))
                time.sleep(.08)

    def capture(label):
        # The display can hold two credits. Move the pointer outside the
        # menus and drain both, then read the actual application frame.
        time.sleep(.45)
        for offset in range(4):
            point(65 + offset, 536)
            image = frame()
        image.save(tmp / ("wayland-menu-" + label + ".png"))
        return image

    def setting_toggle(image):
        # Find the first blue switch in the native settings card. The
        # active accent and the track move slightly with font metrics.
        pixels = image.convert("RGB").load()
        locations = [(x, y) for y in range(105, 207) for x in range(946, 1066)
                     if pixels[x, y][2] > 175 and pixels[x, y][2] > pixels[x, y][0] + 75]
        assert len(locations) > 65, "Automatic global menu control not enabled"
        return tuple(sum(points) // len(locations) for points in zip(*locations))

    def policy(on):
        path = folder / "config/luminux/menu-preferences.json"
        cache = folder / "cache/luminux/menus.json"
        runtime_file = tmp / "w/luminux-menus/policy"
        return (path.is_file() and json.loads(path.read_bytes())["automatic"] is on
                and json.loads(cache.read_bytes())["automatic"] is on
                and "automatic=" + str(on).lower() in runtime_file.read_text().splitlines())

    def edited(name):
        token = ("menutest" + name).encode()
        if name in ("writer", "calc"):
            path = folder / ("writer.odt" if name == "writer" else "calc.ods")
            try:
                with zipfile.ZipFile(path) as doc:
                    return token in doc.read("content.xml")
            except (OSError, KeyError, zipfile.BadZipFile):
                return False
        return token in (folder / (name + ".txt")).read_bytes()

    def exercise(name):
        trace = folder / (name + ".trace")
        ended = folder / (name + ".exit")

        def wire():
            if ended.is_file():
                raise AssertionError(f"{name} exited before completing the interaction ({ended.read_text()})")
            try:
                with trace.open("rb") as log:
                    return log.read(8 * 1024 * 1024)
            except FileNotFoundError:
                return b""

        def mapped():
            lines = wire()
            if name in SANDBOXED:
                # The protected browser captures its own stderr. Check the
                # actual renderer in the nested namespace for both clients.
                return renderer_is_sandboxed(SANDBOXED[name])
            return b".get_toplevel(" in lines and b".attach(wl_buffer" in lines and b".commit(" in lines

        before = capture(name + "-previous")
        (folder / (name + ".start")).touch()
        if name in SANDBOXED:
            wait_for(mapped, 26, "No sandboxed renderer with nested PIDs and seccomp")
            if name == "chromium":
                assert (tmp / "browser.status").read_text().split() == ["chromium", "normal", "software", "private"]
            print("Verified renderer sandbox", runtime, name, flush=True)
            time.sleep(4 if name == "codium" else 1)
        else:
            wait_for(mapped, 22, "No configured Wayland window and buffer")
        if name == "settings":
            wait_for((folder / "cache/luminux/menus.json").exists, 15, "Settings did not read menu profiles")
        if name == "firefox":
            wait_for(lambda: b"Cutefish Menu Probe" in wire(), 18, "Local Firefox document did not open")
        if name in ("tea", "featherpad"):
            time.sleep(6)
            for line in wire().splitlines():
                if any(key in line.lower() for key in (b"warning", b"set_address", b"qt.", b"appmenu")):
                    print("Qt menu trace", name, line[:300], flush=True)
        else:
            time.sleep(.85)
        image = capture(name)
        delta = ImageChops.difference(before, image).convert("L")
        assert sum(delta.histogram()[24:]) > 3500, "No visible application change"
        protocols = [p.decode() for p in (b"set_dbus_properties", b"set_address", b"set_main_menu") if p in wire()]
        print("Mapped", name, runtime, "export requests", protocols, flush=True)
        if name == "settings":
            switch = setting_toggle(image)
            for on in (False, True):
                click(*switch)
                wait_for(lambda: policy(on), 12, f"Automatic integration did not switch to {on}")
                capture("settings-" + ("enabled" if on else "disabled"))
            print("Verified Settings switch, persisted policy and live session update", runtime, flush=True)
            return
        if name == "firefox":
            # A second window must retain a usable File menu, even when the
            # browser can expose only local controls.
            initial = wire().count(b".get_toplevel(")
            keys(0xffe3, ord("n"))
            wait_for(lambda: wire().count(b".get_toplevel(") > initial, 10, "Firefox New Window failed")
            image = capture(name + "-second")
        # F10 on GTK 4 opens the application menu. Elsewhere ask for File
        # through the app's normal mnemonic. Record the visual result without
        # confusing it with a command sent by the desktop.
        if name == "gnome":
            keys(0xffc7)
        else:
            keys(0xffe9, ord("f"))
        popup = capture(name + "-menu")
        changed = sum(ImageChops.difference(image, popup).convert("L").histogram()[24:])
        print("Menu shortcut", name, "pixels changed", changed, "popup requests", wire().count(b".get_popup("), flush=True)
        keys(0xff1b)
        if name == "chromium":
            assert changed > 3000, "No visible Chromium menu"
            type_command("menutestchromium")
            result = capture("chromium-typed")
            assert sum(rgb[:3] == (187, 239, 200) for rgb in result.getdata()) > 6000, "Lost page input"
            return
        if name == "firefox":
            keys(0xffe3, ord("w"))
            capture("firefox-back")
            return
        # Save into the already-opened disposable document. Verify its bytes
        # rather than treating pixels, a keyboard event or a live PID as proof.
        keys(0xffe3, 0xff57)
        type_command("menutest" + name)
        keys(0xffe3, ord("s"))
        wait_for(lambda: edited(name), 10, "Save did not write the typed document marker")
        capture(name + "-saved")
        print("Verified document edit and save", name, runtime, flush=True)

    failures = []
    try:
        private = (tmp / "ns-state").read_text().strip() == "ready"
        if not private:
            print("Skipping Chromium and VSCodium without browser namespace support", runtime, flush=True)
            if runtime == "chroot":
                failures.append(("chroot", "Private browser namespace required"))
        for name in CASES + (tuple(SANDBOXED) if private else ()):
            try:
                exercise(name)
            except AssertionError as error:
                print("Menu interaction failure", runtime, name, error, flush=True)
                failures.append((name, str(error)))
                capture(name + "-failure")
            finally:
                (folder / (name + ".stop")).touch()
                wait_for((folder / (name + ".exit")).exists, 42, "Guest did not stop " + name)
                errors = folder / (name + ".errors")
                if failures and failures[-1][0] == name and errors.is_file():
                    print("Guest diagnostics", runtime, name, errors.read_bytes(), flush=True)
        wait_for((folder / "complete").exists, 8, "Guest did not finish")
    finally:
        (folder / "abort").touch()
    assert not failures, failures


if __name__ == "__main__":
    guest()
