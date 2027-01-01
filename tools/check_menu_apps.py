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

CASES = ("settings", "tea-local", "tea", "featherpad-local", "featherpad",
         "gnome", "writer", "calc", "firefox-baseline", "firefox")
SANDBOXED = {"chromium": "/usr/lib/chromium/chromium",
             "codium": "/usr/share/codium/codium", "codiumclassic": "/usr/share/codium/codium"}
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
    if name in ("chromium", "firefox"):
        # Reproduce a guest which supplies only Close. Give GTK the
        # same incomplete layout through both configuration paths.
        # Keep the running desktop and baseline Firefox profile untouched.
        config = ROOT / ("chrome" if name == "chromium" else "firefox-config")
        ini = config / "gtk-3.0/settings.ini"
        keyfile = config / "glib-2.0/settings/keyfile"
        ini.parent.mkdir(parents=True)
        keyfile.parent.mkdir(parents=True)
        ini.write_text("[Settings]\ngtk-decoration-layout=menu:close\n")
        keyfile.write_text("[org/gnome/desktop/wm/preferences]\nbutton-layout='appmenu:close'\n")
        env.update(XDG_CONFIG_HOME=str(config), GSETTINGS_BACKEND="keyfile", LUMINUX_MENU_TRACE="1")
    if name == "chromium":
        # Exercise the protected Luminux launcher. Never interact with a
        # sandbox warning. Verify its status and renderer before sending keys.
        page = ROOT / "local.html"
        page.write_text('<title>Menu test</title><h1>Local keyboard test</h1>'
                        '<input autofocus oninput="if (this.value === \'menutestchromium\') '
                        'document.body.style.background = \'#bbefc8\'">')
        env.update(XDG_CONFIG_HOME=str(ROOT / "chrome"), XDG_CACHE_HOME=str(ROOT / "chrome-cache"))
        return ["/tmp/luminux-browser", "--browser=chromium", page.as_uri()]
    if name in ("firefox-baseline", "firefox"):
        if name == "firefox-baseline":
            # Test the same document with the GTK startup list cleared and
            # the Cutefish adapter disabled, even if loaded via GTK settings.
            env.pop("GTK3_MODULES", None)
            env.pop("MOZ_GTK_TITLEBAR_DECORATION", None)
            env["LUMINUX_MENU_DISABLE"] = "1"
        profile = ROOT / (name + "-profile")
        profile.mkdir()
        (profile / "user.js").write_text(
            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("browser.aboutwelcome.enabled", false);\n'
            'user_pref("browser.startup.homepage_override.mstone", "ignore");\n'
            'user_pref("startup.homepage_welcome_url", "");\n'
            'user_pref("startup.homepage_welcome_url.additional", "");\n')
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
    if name.startswith("tea"):
        # TEA 63.3.0 uses a singleton QSharedMemory key. Isolate its Qt
        # temporary IPC files between baseline and integrated launches.
        ipc = ROOT / (name + "-tmp")
        ipc.mkdir(mode=0o700)
        env["TMPDIR"] = str(ipc)
    if name.endswith("-local"):
        # Baseline for the same Debian Qt application, isolated to this
        # process. No persistent changes to the user's preference file.
        env["LUMINUX_MENU_DISABLE"] = "1"
        name = name.removesuffix("-local")
    if name in ("tea", "featherpad"):
        env["QT_LOGGING_RULES"] = "qt.qpa.menu.debug=true"
    if name in ("codium", "codiumclassic"):
        config = ROOT / (name + "-config")
        env.update(XDG_CONFIG_HOME=str(config), XDG_CACHE_HOME=str(ROOT / (name + "-cache")))
        data = config / "VSCodium"
        (data / "User").mkdir(parents=True)
        settings = {"workbench.startupEditor": "none", "update.mode": "none", "telemetry.telemetryLevel": "off",
                    "extensions.autoCheckUpdates": False, "extensions.autoUpdate": False}
        if name == "codiumclassic":
            settings.update({"window.titleBarStyle": "native", "window.menuBarVisibility": "classic"})
        (data / "User/settings.json").write_text(json.dumps(settings))
        # codiumclassic supplies the setting explicitly. The ordinary editor
        # must get a native frame via actual installation discovery.
        subprocess.run(["python3", "-I", "/tmp/menu_integration.py", "sync"], env=env, timeout=24, check=True)
        print("VSCodium native setting", name, '"window.titleBarStyle"' in
              (data / "User/settings.json").read_text(), flush=True)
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


def check_toplevels():
    # Exercise GTK 3's own decoration requests in one process, including
    # explicit frameless windows and a header that must keep its widgets.
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    windows = [Gtk.Window(title="Fixture " + str(i)) for i in range(3)]
    for win in windows:
        win.set_default_size(340, 165)
        win.add(Gtk.Label(label=win.get_title()))
    windows[1].set_decorated(False)
    header = Gtk.HeaderBar(title="Fixture 2", show_close_button=True)
    header.pack_start(Gtk.Button(label="Keep this action"))
    windows[2].set_titlebar(header)
    windows[2].set_default_size(560, 240)
    for win in windows:
        win.show_all()

    def check(expected):
        last = {}
        end = time.monotonic() + 5
        while time.monotonic() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            reply = subprocess.check_output(["dbus-send", "--session", "--print-reply=literal",
                "--reply-timeout=3000", "--dest=org.cutefish.WindowDebug1", "/org/cutefish/WindowDebug1",
                "org.cutefish.WindowDebug1.ListWindows"], timeout=5)
            shown = [w for w in json.loads(reply) if w["visible"] and w["title"].startswith("Fixture ")]
            last = {w["title"]: (w["decorated"], len(w.get("captionButtons", []))) for w in shown}
            goal = {"Fixture " + str(i): (value, 3 if value else 0) for i, value in enumerate(expected)}
            if last == goal:
                return next(w for w in shown if w["title"] == "Fixture 2")
            time.sleep(.08)
        raise AssertionError((last, goal))

    try:
        check([True, False, False])
        windows[1].set_decorated(True)
        check([True, True, False])
        windows[1].set_decorated(False)
        embedded = check([True, False, False])
        assert embedded["active"], "Expected the last GTK window to have focus"
        stage = ROOT / "header.writing"
        stage.write_text(json.dumps({k: embedded.get(k) for k in ("bounds", "decorated", "captionButtons")}))
        stage.replace(ROOT / "header.ready")
        end = time.monotonic() + 8
        while not (ROOT / "header.captured").exists():
            assert time.monotonic() < end, "No GTK 3 capture"
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(.03)
    finally:
        for win in windows:
            win.destroy()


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
                deadline = time.monotonic() + (90 if name.startswith("firefox") or name == "chromium" else 65)
                query = ROOT / (name + ".query")
                while not stop.exists() and not (ROOT / "abort").exists() and time.monotonic() < deadline:
                    if process.poll() is not None:
                        break
                    if query.exists():
                        query.unlink()
                        # Query the same nested compositor that receives the pointer clicks.
                        # Never record titles or any of the browser's document contents.
                        reply = subprocess.check_output(["dbus-send", "--session", "--print-reply=literal",
                            "--reply-timeout=3000", "--dest=org.cutefish.WindowDebug1", "/org/cutefish/WindowDebug1",
                            "org.cutefish.WindowDebug1.ListWindows"], timeout=5)
                        fields = ("id", "appId", "bounds", "state", "active", "visible", "minimizedGeometry",
                                  "decorated", "captionButtons", "titleBar")
                        state = [{key: w.get(key) for key in fields} for w in json.loads(reply) if not w["popup"]]
                        stage = ROOT / (name + ".writing")
                        stage.write_text(json.dumps(state))
                        stage.replace(ROOT / (name + ".windows"))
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
    with (ROOT / "frame-status").open("wb") as out:
        result = subprocess.run(["/usr/bin/python3", "-I", __file__, "--frames"],
                                stdout=out, stderr=out, timeout=30,
                                env=dict({k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"},
                                         LUMINUX_MENU_TRACE="1", WAYLAND_DEBUG="client"))
    (ROOT / "complete").write_text(str(result.returncode))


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

    def setting_toggle(image, top=105):
        # Locate the active track in the requested settings card.
        pixels = image.convert("RGB").load()
        locations = [(x, y) for y in range(top, top + 75) for x in range(946, 1066)
                     if pixels[x, y][2] > 175 and pixels[x, y][2] > pixels[x, y][0] + 75]
        assert len(locations) > 65, "Expected an enabled switch"
        return tuple(sum(points) // len(locations) for points in zip(*locations))

    def policy(on, app=None):
        path = folder / "config/luminux/menu-preferences.json"
        cache = folder / "cache/luminux/menus.json"
        runtime_file = tmp / "w/luminux-menus/policy"
        if not (path.is_file() and cache.is_file() and runtime_file.is_file()):
            return False
        prefs, state = json.loads(path.read_bytes()), json.loads(cache.read_bytes())
        active = runtime_file.read_text().splitlines()
        if app is None:
            return (prefs["automatic"] is on and state["automatic"] is on
                    and "automatic=" + str(on).lower() in active)
        aliases = next((r["aliases"] for r in state["inventory"] if r["id"] == app), [])
        allowed = next((r["enabled"] for r in state["apps"] if r["id"] == app), None)
        assert aliases and allowed is not None, f"No indexed aliases for {app}"
        denied = {line.removesuffix("=true") for line in active if line.endswith("=true") and line != "automatic=true"}
        return (prefs["automatic"] and state["automatic"] and "automatic=true" in active
                and prefs["disabled"] == ([] if on else [app]) and allowed is on
                and denied == (set() if on else set(aliases)))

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

    firefox_titles = {}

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
            time.sleep(4 if name.startswith("codium") else 1)
        else:
            wait_for(mapped, 22, "No configured Wayland window and buffer")
        if name.endswith("-local"):
            from check_menu_qt import check_local
            time.sleep(.85)
            check_local(name, tmp, runtime, point, click, frame, keys, capture, wire)
            return
        if name == "settings":
            wait_for((folder / "cache/luminux/menus.json").exists, 15, "Settings did not read menu profiles")
        if name in ("firefox-baseline", "firefox"):
            # PRoot may map the browser chrome while the content process
            # cannot load a file URI. Exercise the browser's own controls
            # separately and report whether the page actually rendered.
            if runtime == "proot":
                wait_for(lambda: b"Firefox" in wire() and b".set_title(" in wire(), 20,
                         "Firefox did not initialize a browser window")
                end = time.monotonic() + 12
                while time.monotonic() < end and b"Cutefish Menu Probe" not in wire():
                    time.sleep(.25)
            else:
                wait_for(lambda: b"Cutefish Menu Probe" in wire(), 18, "Local Firefox document did not open")
            trace_data = wire()
            firefox_titles[name] = b"Cutefish Menu Probe" in trace_data
            print("Firefox local document title observed", runtime, name, firefox_titles[name], flush=True)
            if not firefox_titles[name]:
                # Do not publish URLs or raw process logs.
                hints = [token.decode() for token in (b"Sandbox: ", b"clone() failure", b"SIGSYS",
                         b"SIGSEGV", b"SIGABRT", b"exited on signal", b"Tab crash reporter",
                         b"CanCreateUserNamespace", b"seccomp") if token in trace_data]
                print(f"::warning::Firefox ESR {runtime} {name} did not render the local document. "
                      f"Only browser controls are being exercised. Diagnostic markers {hints}", flush=True)
        if name in ("tea", "featherpad"):
            capture(name + "-initial")
            time.sleep(5)
            for line in wire().splitlines():
                if b"qt.qpa.menu:" in line and b"depth" not in line:
                    continue
                if any(key in line.lower() for key in (b"warning", b"set_address", b"qt.", b"appmenu",
                                                        b"luminux", b"get_toplevel")):
                    print("Qt menu trace", name, line[:300], flush=True)
        else:
            time.sleep(.85)
        image = capture(name)
        delta = ImageChops.difference(before, image).convert("L")
        assert sum(delta.histogram()[24:]) > 3500, "No visible application change"
        if name in ("tea", "featherpad", "gnome", "writer", "calc", "firefox", "chromium", "codium", "codiumclassic"):
            for line in wire().splitlines():
                if b"decoration" in line and (b".request_mode(" in line or b".mode(" in line or b".set_mode(" in line):
                    print("Title mode", name, line[:135], flush=True)
            from check_menu_controls import check_faces, active_window
            window = active_window(folder, name)
            print("Window decoration", name, runtime, window, flush=True)
            controls = check_faces(image, tmp, name, runtime, window)
        protocols = [p.decode() for p in (b"set_dbus_properties", b"set_address", b"set_main_menu") if p in wire()]
        print("Mapped", name, runtime, "export requests", protocols, flush=True)
        if name == "settings":
            switch = setting_toggle(image)
            for on in (False, True):
                click(*switch)
                wait_for(lambda: policy(on), 12, f"Automatic integration did not switch to {on}")
                capture("settings-" + ("enabled" if on else "disabled"))
            click(565, 284)
            type_command("featherpad")
            switch = setting_toggle(capture("settings-search"), 340)
            for on in (False, True):
                click(*switch)
                wait_for(lambda: policy(on, "featherpad.desktop"), 12, f"FeatherPad did not switch to {on}")
                capture("settings-featherpad-" + ("enabled" if on else "disabled"))
            print("Verified Settings search, global and app switches, persisted and runtime policies", runtime, flush=True)
            return
        if name in ("firefox-baseline", "firefox"):
            # A second window must retain a usable application menu, even when the
            # browser can expose only local controls.
            initial = wire().count(b".get_toplevel(")
            keys(0xffe3, ord("n"))
            wait_for(lambda: wire().count(b".get_toplevel(") > initial, 10, "Firefox New Window failed")
            image = capture(name + "-second")
            if name == "firefox":
                second = active_window(folder, name)
                assert second["id"] != window["id"]
                close_button = check_faces(image, tmp, name, runtime, second)[0]
        if name in ("writer", "calc"):
            keys(0xffe3, 0xff57)
            type_command("menutest" + name)
            image = capture(name + "-edited")
            assert not edited(name), "Document was saved before clicking File > Save"
        if name in ("tea", "featherpad"):
            from check_menu_qt import check_qt
            check_qt(name, tmp, runtime, point, click, frame, keys, capture, wire)
        else:
            # The native session maps Alt+F to Find on these clients. Click
            # the visible File item (Cutefish, or local in VSCodium), the
            # Firefox application menu, or use GTK 4's F10 menu access.
            if name == "gnome":
                keys(0xffc7)
            elif name in ("codium", "codiumclassic"):
                # Both native profiles retain Electron's File menu.
                title = image.crop((145, 8, 285, 24)).convert("L")
                if sum(title.histogram()[170:]) > 75:
                    click(166, 16)
                else:
                    print("No global labels beside VSCodium. Opening the classic local File menu.", flush=True)
                    click(55, 79)
            else:
                target = {"writer": (223, 16), "calc": (206, 16), "chromium": (268, 16),
                          "firefox": (1255, 131), "firefox-baseline": (1255, 95)}
                click(*target[name])
            popup = capture(name + "-menu")
            changed = sum(ImageChops.difference(image, popup).convert("L").histogram()[24:])
            print("Menu interaction", name, "pixels changed", changed,
                  "popup requests", wire().count(b".get_popup("), flush=True)
            assert changed > 3000, "No visible menu"
            if name in ("writer", "calc"):
                # File > Save on both Debian VCL menus. Require the
                # document change without sending a keyboard shortcut.
                click(238 if name == "writer" else 219, 377)
                wait_for(lambda: edited(name), 12, "Global Save did not write the OpenDocument marker")
                capture(name + "-saved")
                print("Verified global File > Save on disk", name, runtime, flush=True)
                return
            if name == "chromium":
                click(294, 55)  # File > New tab
                new_tab = capture("chromium-new-tab")
                heading = (138, 162, 450, 200)
                def changes(other):
                    delta = ImageChops.difference(image.crop(heading), other.crop(heading)).convert("L")
                    return sum(delta.histogram()[32:])
                assert changes(new_tab) > 500, "New tab did not replace the local page"
                keys(0xffe3, ord("w"))
                assert changes(capture("chromium-returned")) < 150, "Original page did not return"
                print("Verified Chromium global File > New tab and return", runtime, flush=True)
            else:
                keys(0xff1b)
                time.sleep(.25)
            if name == "gnome":
                assert b".get_popup(" in wire(), "GTK 4 application menu did not open"
        if name == "chromium":
            click(220, 232)
            type_command("menutestchromium")
            result = capture("chromium-typed")
            assert sum(rgb[:3] == (187, 239, 200) for rgb in result.getdata()) > 6000, "Lost page input"
        if name in ("firefox-baseline", "firefox"):
            assert b".get_popup(" in wire(), "Missing Firefox application popup"
            if name == "firefox":
                click(*close_button)
                wait_for(lambda: active_window(folder, name)["id"] == window["id"], 8,
                         "Closing the secondary Firefox window did not return to the original")
                print("Verified Close on second Firefox window", runtime, flush=True)
            else:
                keys(0xffe3, ord("w"))
            capture(name + "-back")
            if name == "firefox" and firefox_titles.get("firefox-baseline"):
                assert firefox_titles[name], "The Firefox content process regressed with integration on"
            if name == "firefox-baseline":
                return
        if name in ("firefox", "chromium"):
            from check_menu_controls import check_controls
            if name == "firefox":
                assert b"luminux-gtk3: restored title buttons" in wire(), "Firefox GTK button layout was not repaired"
                print("Firefox corrected incomplete GTK layout", runtime, flush=True)
            check_controls(name, runtime, folder, click, capture, keys, wire)
            return
        # Save into the already-opened disposable document. Verify its bytes
        # rather than treating pixels, a keyboard event or a live PID as proof.
        if name in ("gnome", "codium", "codiumclassic"):
            # Menu dismissal can leave focus on the header. Place the caret
            # in the blank second line before typing the document marker.
            click(435, 217)
        else:
            keys(0xffe3, 0xff57)
        type_command("menutest" + name)
        keys(0xffe3, ord("s"))
        wait_for(lambda: edited(name), 10, "Save did not write the typed document marker")
        capture(name + "-saved")
        print("Verified document edit and save", name, runtime, flush=True)
        if name == "gnome":
            click(*controls[0])
            wait_for(ended.exists, 10, "GTK 4 header Close did not close the document window")
            assert ended.read_text() == "0", "Editor did not exit cleanly"
            print("Verified GTK 4 header Close", runtime, flush=True)
        if name == "tea":
            # Let Qt release its single-instance key before the next run.
            keys(0xffe3, ord("q"))
            wait_for(ended.exists, 6, "TEA did not quit")
            assert ended.read_text() == "0", "TEA exited abnormally"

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
        ready = folder / "header.ready"
        wait_for(lambda: ready.exists() or (folder / "complete").exists(), 40, "Guest did not finish")
        if ready.exists():
            from check_menu_controls import check_faces
            try:
                check_faces(capture("gtk3-header"), tmp, "gtk3-header", runtime, json.loads(ready.read_text()))
            except AssertionError as error:
                failures.append(("GTK 3 header", str(error)))
            finally:
                (folder / "header.captured").touch()
        wait_for((folder / "complete").exists, 12, "GTK 3 fixture did not exit")
        status = (folder / "frame-status").read_bytes()
        if b"installed Cutefish title button theme" not in status:
            failures.append(("GTK 3", "Missing Cutefish title button theme"))
        for line in status.splitlines():
            if any(marker in line for marker in (b"luminux-gtk3:", b"request_mode(", b"CRITICAL", b"WARNING")):
                print("GTK 3 decoration", runtime, line[:160], flush=True)
        if (folder / "complete").read_text() != "0":
            print("Frame test error", runtime, status[-1000:], flush=True)
            failures.append(("GTK 3", "Incorrect per-window frame state"))
        else:
            print("Verified GTK 3 native, embedded and frameless windows and switching modes", runtime, flush=True)
    finally:
        (folder / "abort").touch()
    assert not failures, failures


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--frames"]:
        check_toplevels()
    else:
        guest()
