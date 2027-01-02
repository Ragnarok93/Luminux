#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline negative cases for the ARM64 ArtCraft worker."""
import hashlib
import io
import json
import os
import signal
import sys
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ASSETS = Path(__file__).resolve().parents[1] / "app/src/main/assets"
WORKER = ASSETS / "artcraft.py"
api = runpy.run_path(str(WORKER))
release = api["RELEASES"]["photocraft"]


class Worker(unittest.TestCase):
    def test_release_table(self):
        for slug, app in api["RELEASES"].items():
            self.assertEqual(app.name.lower(), slug)
            self.assertRegex(app.sha256, "^[0-9a-f]{64}$")
            self.assertRegex(app.version, r"^\d+\.\d+\.\d+$")
            self.assertEqual(app.url, f"https://github.com/storytold/{slug}/releases/download/"
                             f"v{app.version}/{slug}-{app.version}-linux-aarch64.deb")
            self.assertTrue(0 < app.size < 512 * 1024**2)

    def test_reject_unlisted_requests(self):
        for slug in ("../photocraft", "photocraft-cli", "photocraft;id", "https://example.com", "other"):
            self.assertEqual(subprocess.run(["python3", "-I", WORKER, "download", slug, "unused"]).returncode, 64)

    def test_refuse_incomplete_or_changed_bytes_before_dpkg(self):
        data = b"expected bytes"
        pin = release._replace(size=len(data), sha256=hashlib.sha256(data).hexdigest())
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        space = self.enterContext(patch("shutil.disk_usage"))
        space.return_value.free = 3 * 1024**3
        request = self.enterContext(patch("urllib.request.build_opener")).return_value.open
        inspect = self.enterContext(patch("subprocess.check_output"))
        for i, payload in enumerate((data[:-1], data + b"x", b"x" + data[1:])):
            response = request.return_value = io.BytesIO(payload)
            response.status = 200
            with self.assertRaises(ValueError):
                api["download"]("photocraft", pin, root / str(i))
        inspect.assert_not_called()
        request.side_effect = TimeoutError()
        with self.assertRaises(SystemExit) as failed:
            api["download"]("photocraft", pin, root / "timeout")
        self.assertEqual(failed.exception.code, 101)
        space.return_value.free = 0
        request.reset_mock()
        with self.assertRaises(SystemExit) as failed:
            api["download"]("photocraft", pin, root / "full")
        self.assertEqual(failed.exception.code, 102)
        request.assert_not_called()

    def test_reject_wrong_control_fields(self):
        for fields in (["photocraft-cli"], ["photocraft", "amd64"], ["photocraft", "arm64", "1.0.0"]):
            with patch("subprocess.check_output", side_effect=fields), self.assertRaises(ValueError):
                api["check_package"](Path("fixture.deb"), "photocraft", release)


class Desktop(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.status = self.root / "artcraft.status"
        self.adapter = runpy.run_path(str(ASSETS / "artcraft_launch.py"))
        self.icd = self.root / "guest-vk.json"
        self.icd.touch()
        self.icd.with_suffix(".so").touch()
        self.notify = Mock()
        self.enterContext(patch.dict(self.adapter["launch"].__globals__, ICD=self.icd,
                                    DELIVERY=self.root / "delivery.py", STATUS=self.status, RUNTIME=self.root, notify=self.notify))
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.root),
            "LUMINUX_ARTCRAFT_GPU": "xclipse", "LIBGL_ALWAYS_SOFTWARE": "1",
            "LD_LIBRARY_PATH": "/opt/old", "MESA_VK_WSI_DEBUG": "sw",
            "WAYLAND_DISPLAY": "cutefish-0", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/test"
        }, clear=True))

    def test_upgrade_and_removal_leave_publisher_and_custom_commands_intact(self):
        commands, programs, entries = (self.root / d for d in ("bin", "programs", "entries"))
        for d in (commands, programs, entries):
            d.mkdir()
        for key in api["RELEASES"]:
            program = programs / key
            program.write_bytes(b"publisher")
            program.chmod(0o700)
            (entries / f"ai.storyteller.{key}.desktop").write_text("unchanged")
        personal = commands / "filmcraft"
        personal.write_text("custom")
        for _ in range(2):
            self.adapter["sync"](commands, programs, entries)
        for key in api["RELEASES"]:
            if key != "filmcraft":
                self.assertTrue((commands / key).samefile(ASSETS / "artcraft_launch.py"))
            self.assertEqual((programs / key).read_bytes(), b"publisher")
            self.assertEqual((entries / f"ai.storyteller.{key}.desktop").read_text(), "unchanged")
            (programs / key).unlink()
        self.adapter["sync"](commands, programs, entries)
        self.assertEqual(list(commands.iterdir()), [personal])
        self.assertEqual(personal.read_text(), "custom")

    def test_private_editor_requires_trusted_receipt_enabled_policy_and_exact_version(self):
        choose = self.adapter["editor"]
        root = self.root / "opt/luminux-artcraft"
        self.enterContext(patch.dict(choose.__globals__, BUILDS=root))
        version = release.version + "-1"
        key = "photocraft"
        publisher = "/usr/bin/" + key
        env = {"WAYLAND_DISPLAY": "cutefish-0", "LUMINUX_ARTCRAFT_MENU": "1"}
        self.assertEqual(choose(key, env), publisher)
        self.assertNotIn("LUMINUX_ARTCRAFT_MENU", env)
        directory = root / key / version
        directory.mkdir(parents=True)
        candidate = directory / key
        header = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"
        candidate.write_bytes(header)
        candidate.chmod(0o755)
        receipt = directory / "verified.json"
        receipt.write_text(json.dumps({"schema": 1, "package": key, "version": version,
                                       "publisher": release.sha256, "editor": hashlib.sha256(header).hexdigest(),
                                       "protocol": "cutefish-main-menu-v1"}))
        lstat = Path.lstat

        def root_stat(path):
            info = lstat(path)
            return Mock(st_mode=info.st_mode, st_uid=0)

        self.enterContext(patch.object(Path, "lstat", root_stat))
        policy = self.enterContext(patch("subprocess.run", return_value=Mock(returncode=0)))
        package = self.enterContext(patch("subprocess.check_output", return_value="installed arm64 " + version))
        self.assertEqual(choose(key, env), str(candidate))
        self.assertEqual(env["LUMINUX_ARTCRAFT_MENU"], "1")
        self.assertEqual(env["LUMINUX_ARTCRAFT_KEY"], hashlib.sha256(key.encode()).hexdigest())
        self.assertEqual(policy.call_args.args[0][-2:], ["allowed", "ai.storyteller.photocraft.desktop"])
        policy.return_value.returncode = 1
        self.assertEqual(choose(key, env), publisher)
        self.assertNotIn("LUMINUX_ARTCRAFT_MENU", env)
        self.assertNotIn("LUMINUX_ARTCRAFT_KEY", env)
        policy.return_value.returncode = 0
        package.return_value = "installed arm64 99.0.0-1"
        self.assertEqual(choose(key, env), publisher)
        package.return_value = "installed arm64 " + version
        # Both Linux guests may remap ownership to the launching UID.
        def guest_stat(path):
            return Mock(st_mode=lstat(path).st_mode, st_uid=11001)
        with patch.object(Path, "lstat", guest_stat), patch("os.getuid", return_value=11001):
            self.assertEqual(choose(key, env), publisher)
            with patch.dict(choose.__globals__, PRIVATE_PINS={(key, version): "0" * 64}):
                self.assertEqual(choose(key, env), publisher)
            pins = {(key, version): hashlib.sha256(header).hexdigest()}
            with patch.dict(choose.__globals__, PRIVATE_PINS=pins):
                self.assertEqual(choose(key, env), str(candidate))
                with patch("os.getuid", return_value=1000):
                    self.assertEqual(choose(key, env), publisher)
        candidate.chmod(0o777)
        self.assertEqual(choose(key, env), publisher)
        candidate.chmod(0o755)
        candidate.write_bytes(header + b"changed")
        self.assertEqual(choose(key, env), publisher)
        candidate.write_bytes(header)
        receipt.write_text("{}")
        self.assertEqual(choose(key, env), publisher)

    def test_private_editor_resources_follow_the_version_matched_publisher(self):
        choose = self.adapter["editor"]
        root = self.root / "opt/luminux-artcraft"
        self.enterContext(patch.dict(choose.__globals__, BUILDS=root))
        self.enterContext(patch("subprocess.run", return_value=Mock(returncode=0)))
        status = self.enterContext(patch("subprocess.check_output"))
        for key, variable, path in (("vectorcraft", "VECTORCRAFT_FONTS_DIR", "/usr/share/vectorcraft/fonts"),
                                    ("pdfcraft", "PDFCRAFT_MODELS", "/usr/share/pdfcraft/models")):
            item = api["RELEASES"][key]
            version = item.version + "-1"
            folder = root / key / version
            folder.mkdir(parents=True)
            binary = folder / key
            binary.write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00")
            binary.chmod(0o755)
            digest = hashlib.sha256(binary.read_bytes()).hexdigest()
            receipt = {"schema": 1, "package": key, "version": version, "publisher": item.sha256,
                       "editor": digest, "protocol": "cutefish-main-menu-v1"}
            (folder / "verified.json").write_text(json.dumps(receipt))
            with patch.dict(choose.__globals__["PRIVATE_PINS"], {(key, version): digest}):
                status.return_value = "installed arm64 99.0.0-1"
                env = {"WAYLAND_DISPLAY": "cutefish-0"}
                self.assertEqual(choose(key, env), "/usr/bin/" + key)
                self.assertNotIn(variable, env)
                status.return_value = "installed arm64 " + version
                self.assertEqual(choose(key, env), str(binary))
                self.assertEqual(env[variable], path)
                env[variable] = "/custom"
                self.assertEqual(choose(key, env), str(binary))
                self.assertEqual(env[variable], "/custom")

    def test_session_client_dispatch(self):
        # Test argument preservation and the environment decision separately
        # from the live native EGL and Wayland presentation checks.
        script = Path(__file__).with_name("desktop.sh").read_text()
        wrapper = script.split("<<'CLIENT_ENV'\n", 1)[1].split("\nCLIENT_ENV\n", 1)[0]
        policy = self.root / "clients.status"
        wrapper = wrapper.replace("/tmp/clients.status", str(policy))
        document = "project one; $HOME"
        command = ["python3", "-c", "import json,os,sys;print(json.dumps([sys.argv[1],dict(os.environ)]))", document]
        for selection, gpu, gl in (
                ("xclipse zink", "xclipse", True), ("adreno zink-off", "adreno", False),
                ("xclipse zink-sync", "xclipse", True), ("adreno zink-sync", "adreno", True),
                ("xclipse zink-wsi", "xclipse", True), ("xclipse zink-linear", "xclipse", True),
                ("xclipse zink-unverified", "xclipse", True), ("adreno zink-unverified", "adreno", True),
                ("xclipse zink-cold-unverified", "xclipse", True),
                ("xclipse zink-wsi-unverified", "xclipse", True),
                ("xclipse zink-off", "xclipse", False), ("software vk-failed", None, False),
                ("software disabled", None, False), ("software missing", None, False)):
            policy.write_text(selection + "\n")
            child = subprocess.check_output(["/bin/sh", "-c", wrapper, "client", *command],
                                            env=dict(os.environ, GALLIUM_DRIVER="zink", LUMINUX_REQUIRE_ZINK="1",
                                                     ZINK_DEBUG="stale", MESA_SHADER_CACHE_DISABLE="true"))
            argument, env = json.loads(child)
            self.assertEqual(argument, document)
            sync = selection.endswith("zink-sync")
            self.assertEqual(env.get("ZINK_DEBUG"), "flushsync,noreorder" if sync else None)
            self.assertEqual(env.get("MESA_SHADER_CACHE_DISABLE"), "true" if sync or "-cold-" in selection else None)
            self.assertNotIn("LUMINUX_REQUIRE_ZINK", env)
            for name in ("LUMINUX_ARTCRAFT_GPU", "LUMINUX_BROWSER_GPU", "LUMINUX_REEF_GPU"):
                self.assertEqual(env.get(name), gpu)
            self.assertEqual("LIBGL_ALWAYS_SOFTWARE" in env, not gl)
            self.assertEqual(env.get("GALLIUM_DRIVER"), "zink" if gl else None)
            verified = gl and not selection.endswith("-unverified")
            self.assertEqual(env.get("LUMINUX_CLIENT_GL"), ("zink" if verified else "unverified") if gl else "software")
            self.assertEqual(env.get("LUMINUX_REEF_GL"), "zink" if verified else None)
            self.assertEqual(env.get("__EGL_VENDOR_LIBRARY_FILENAMES"), "/tmp/luminux-egl.json" if gl else None)
            self.assertEqual(env["VK_DRIVER_FILES"] == "/tmp/guest-vk.json", bool(gpu))
            wsi = {"xclipse zink-wsi": "noshm", "xclipse zink-linear": "noshm,linear"}.get(
                selection.removesuffix("-unverified"), {"xclipse": "sw,noshm", "adreno": "sw"}.get(gpu))
            self.assertEqual(env.get("MESA_VK_WSI_DEBUG"), wsi)

        for bad in ("xclipse gl-failed", "xclipse gl-blank", "adreno zink junk",
                    "adreno zink-linear", "adreno zink-wsi", "xclipse zink-unverified extra", "", None):
            if bad is None:
                policy.unlink()
            else:
                policy.write_text(bad + "\n")
            child = subprocess.run(["/bin/sh", "-c", wrapper, "client", *command], capture_output=True)
            self.assertEqual((child.returncode, child.stdout), (93, b""))

        # Run the session wrapper with the real executable names and a
        # reporting child. Check basename handling for all launch routes.
        for name in ("cutefish-terminal", "cutefish-calculator", "cutefish-settings",
                     "cutefish-filemanager", "cutefish-system-monitor", "photocraft"):
            client = self.root / name
            client.symlink_to(sys.executable)
            for driver in ("xclipse", "adreno"):
                policy.write_text(driver + " zink\n")
                child = subprocess.check_output(["/bin/sh", "-c", wrapper, "client", str(client), *command[1:]],
                    env=dict(os.environ, GALLIUM_DRIVER="llvmpipe", LIBGL_ALWAYS_SOFTWARE="1",
                             LUMINUX_REQUIRE_ZINK="1"))
                argument, env = json.loads(child)
                self.assertEqual(argument, document)
                self.assertEqual(env["VK_DRIVER_FILES"], "/tmp/guest-vk.json")
                self.assertEqual(env["LUMINUX_ARTCRAFT_GPU"], driver)
                self.assertEqual(env["LUMINUX_CLIENT_GL"], "zink")
                self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
                self.assertEqual(env["GALLIUM_DRIVER"], "zink")
                self.assertEqual(env["MESA_LOADER_DRIVER_OVERRIDE"], "zink")
                self.assertEqual(env["LIBGL_KOPPER_DRI2"], "true")

    def test_graphics_is_local_and_requires_a_verified_icd(self):
        graphics = self.adapter["graphics"]
        for key in api["RELEASES"]:
            route, env = graphics(key)
            self.assertEqual(route, "xclipse")
            self.assertEqual(env["VK_DRIVER_FILES"], str(self.icd))
            self.assertEqual(env["MESA_VK_WSI_DEBUG"], "sw,noshm")
            self.assertEqual(env["NODEVICE_SELECT"], "1")
            self.assertEqual(env["DBUS_SESSION_BUS_ADDRESS"], "unix:path=/tmp/test")
            self.assertEqual(env[key.upper() + "_TITLEBAR"], "system")
            self.assertEqual(env["GTK_USE_PORTAL"], "1")
            self.assertNotIn("LD_LIBRARY_PATH", env)
            self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
            prefer = key in ("photocraft", "filmcraft", "effectcraft", "designcraft")
            self.assertEqual(env.get("WGPU_BACKEND"), "vulkan" if prefer else None)
        self.assertEqual(os.environ["LIBGL_ALWAYS_SOFTWARE"], "1")
        with patch.dict(os.environ, WGPU_BACKEND="gl", PHOTOCRAFT_TITLEBAR="app"):
            route, env = graphics("photocraft")
            self.assertEqual((route, env["WGPU_BACKEND"], env["PHOTOCRAFT_TITLEBAR"]), ("manual", "gl", "app"))
        with patch.dict(os.environ, LUMINUX_ARTCRAFT_GPU="adreno"):
            self.assertEqual(graphics("filmcraft")[1]["MESA_VK_WSI_DEBUG"], "sw")
        for wsi, expected in (("noshm", "noshm"), ("noshm,linear", "noshm,linear"),
                              ("noshm,linear,buffer", "sw,noshm")):
            with patch.dict(os.environ, LUMINUX_CLIENT_GL="zink", MESA_VK_WSI_DEBUG=wsi):
                for key in api["RELEASES"]:
                    for retry in (False, True):
                        env = graphics(key, retry=retry)[1]
                        self.assertEqual(env["MESA_VK_WSI_DEBUG"], expected)
                        self.assertEqual(env["GALLIUM_DRIVER"], "zink")
                with patch.dict(os.environ, LUMINUX_ARTCRAFT_GPU="adreno"):
                    self.assertEqual(graphics("filmcraft")[1]["MESA_VK_WSI_DEBUG"], "sw")
                with patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0"):
                    self.assertEqual(graphics("filmcraft")[1]["MESA_VK_WSI_DEBUG"], "sw,noshm")
                with patch.dict(os.environ, LUMINUX_CLIENT_GL="software"):
                    self.assertEqual(graphics("filmcraft")[1]["MESA_VK_WSI_DEBUG"], "sw,noshm")
        with patch.dict(os.environ, LUMINUX_CLIENT_GL="unverified",
                        __EGL_VENDOR_LIBRARY_FILENAMES="/tmp/luminux-egl.json"):
            env = graphics("filmcraft")[1]
            self.assertEqual(env["GALLIUM_DRIVER"], "zink")
            self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", env)
            self.assertNotEqual(env.get("GSK_RENDERER"), "cairo")
            self.assertEqual(env["__EGL_VENDOR_LIBRARY_FILENAMES"], "/tmp/luminux-egl.json")
        with patch.dict(os.environ, LUMINUX_CLIENT_GL="zink", WGPU_BACKEND="gl"):
            route, gl = graphics("effectcraft")
            self.assertEqual((route, gl["GALLIUM_DRIVER"], gl["WGPU_BACKEND"]), ("manual", "zink", "gl"))
            self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", gl)
            self.assertEqual(graphics("effectcraft", retry=True)[1]["GALLIUM_DRIVER"], "zink")
        with patch.dict(os.environ, LUMINUX_CLIENT_GL="zink"):
            for key in api["RELEASES"]:
                route, retry = graphics(key, retry=True)
                self.assertEqual((route, retry["GALLIUM_DRIVER"]), ("gpu-retry", "zink"))
                self.assertEqual(retry["VK_DRIVER_FILES"], str(self.icd))
                self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", retry)
                self.assertNotIn("PHOTOCRAFT_CPU_CANVAS", retry)
                self.assertNotEqual(retry.get("GSK_RENDERER"), "cairo")
        with patch.dict(os.environ, LUMINUX_CLIENT_GL="software", GALLIUM_DRIVER="zink"):
            route, vk = graphics("filmcraft")
            self.assertEqual((vk["LIBGL_ALWAYS_SOFTWARE"], vk["WGPU_BACKEND"]), ("1", "vulkan"))
            self.assertNotIn("GALLIUM_DRIVER", vk)
        self.icd.with_suffix(".so").unlink()
        with patch.dict(os.environ, LUMINUX_CLIENT_GL="zink"), patch("subprocess.Popen") as start:
            self.assertEqual(self.adapter["launch"]("photocraft", []), 1)
            start.assert_not_called()
        route, env = graphics("photocraft")
        self.assertEqual((route, env["LIBGL_ALWAYS_SOFTWARE"]), ("software", "1"))
        self.assertNotIn("WGPU_BACKEND", env)
        self.assertNotEqual(env["VK_DRIVER_FILES"], str(self.icd))

    def test_automatic_graphics_respects_saved_choices_and_unknown_profiles(self):
        graphics = self.adapter["graphics"]
        for key, variable, name, auto, custom in (
                ("filmcraft", "XDG_DATA_HOME", "graphics-start.json",
                 {"mode": "default", "failures": 1}, {"mode": "software", "failures": 0}),
                ("effectcraft", "XDG_CONFIG_HOME", "prefs.json",
                 {"startup": {"windowGraphics": "auto"}}, {"startup": {"windowGraphics": "gl"}})):
            with self.subTest(key=key), patch.dict(os.environ, {variable: str(self.root)}):
                path = self.root / key / name
                path.parent.mkdir()
                path.write_text(json.dumps(auto))
                self.assertEqual(graphics(key)[1]["WGPU_BACKEND"], "vulkan")
                for text in (json.dumps(custom), "{", "[]", " " * 65536 + json.dumps(auto)):
                    path.write_text(text)
                    route, env = graphics(key)
                    self.assertEqual(route, "manual")
                    self.assertNotIn("WGPU_BACKEND", env)
                    self.assertEqual(path.read_text(), text)
                path.unlink()
                path.symlink_to(self.root / "missing")
                self.assertNotIn("WGPU_BACKEND", graphics(key)[1])

    def test_filmcraft_software_still_has_an_adapter_when_zink_passes(self):
        graphics = self.adapter["graphics"]
        with patch.dict(os.environ, LUMINUX_CLIENT_GL="zink", XDG_DATA_HOME=str(self.root)):
            saved = self.root / "filmcraft/graphics-start.json"
            saved.parent.mkdir()
            saved.write_text('{"mode":"software","failures":0}')
            for args in ([], ["project"], ["--graphics", "software"]):
                route, env = graphics("filmcraft", args=args)
                self.assertEqual((route, env["LIBGL_ALWAYS_SOFTWARE"]), ("manual", "1"))
                self.assertNotIn("GALLIUM_DRIVER", env)
                self.assertNotEqual(env["VK_DRIVER_FILES"], str(self.icd))
            self.assertEqual(graphics("filmcraft", args=["--graphics", "default"])[1]["VK_DRIVER_FILES"],
                             str(self.icd))

    def test_automatic_graphics_is_scoped_to_normal_cutefish_launches(self):
        graphics = self.adapter["graphics"]
        for key, variable in (("filmcraft", "FILMCRAFT_DATA_DIR"), ("photocraft", "PHOTOCRAFT_GPU_ADAPTER"),
                              ("lightcraft", "LIGHTCRAFT_GPU"), ("designcraft", "WGPU_POWER_PREF"),
                              ("vectorcraft", "VECTORCRAFT_GPU_SOFTWARE"), ("anicraft", "ANICRAFT_STAGE_RENDERER")):
            with self.subTest(key=key), patch.dict(os.environ, {variable: "0"}):
                route, env = graphics(key)
                self.assertEqual(route, "manual")
                self.assertEqual(env[variable], "0")
                self.assertNotIn("WGPU_BACKEND", env)
        for key in ("filmcraft", "effectcraft", "designcraft"):
            self.assertNotIn("WGPU_BACKEND", graphics(key, args=["/home/project"])[1])
            with patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0"):
                self.assertNotIn("WGPU_BACKEND", graphics(key)[1])
        for key, args in (("filmcraft", ["--graphics", "default"]), ("photocraft", ["--safe-gpu"])):
            with patch("subprocess.Popen") as start, patch.dict(
                    self.adapter["launch"].__globals__, monitor=lambda *_: (False, True, "graphics")):
                start.return_value.returncode = 1
                self.adapter["launch"](key, args)
                self.assertEqual(start.call_count, 1)
                self.assertNotIn("WGPU_BACKEND", start.call_args.kwargs["env"])
                self.assertEqual(start.call_args.args[0], ["/usr/bin/" + key, *args])

    def test_early_vulkan_failure_releases_only_that_editor_and_driver(self):
        graphics = self.adapter["graphics"]
        with patch("subprocess.Popen") as start, patch.dict(
                self.adapter["launch"].__globals__, monitor=lambda *_: (False, True, "graphics")):
            start.return_value.returncode = 1
            self.adapter["launch"]("filmcraft", [])
            self.assertEqual(start.call_count, 2)
            self.assertEqual(start.call_args_list[0].kwargs["env"]["WGPU_BACKEND"], "vulkan")
            self.assertNotIn("WGPU_BACKEND", start.call_args.kwargs["env"])
            self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", start.call_args.kwargs["env"])
            self.assertEqual(start.call_args.kwargs["env"]["ZINK_DEBUG"], "flushsync,noreorder")
        route, env = graphics("filmcraft")
        self.assertEqual(route, "xclipse")
        self.assertNotIn("WGPU_BACKEND", env)
        self.assertEqual(env["VK_DRIVER_FILES"], str(self.icd))
        self.assertEqual(graphics("designcraft")[1]["WGPU_BACKEND"], "vulkan")
        with patch.dict(os.environ, LUMINUX_ARTCRAFT_GPU="adreno"):
            self.assertEqual(graphics("filmcraft")[1]["WGPU_BACKEND"], "vulkan")
        with patch.dict(self.adapter["launch"].__globals__, RUNTIME=self.root / "new-session"):
            self.assertEqual(graphics("filmcraft")[1]["WGPU_BACKEND"], "vulkan")

    def test_delayed_startup_error_releases_override_without_relaunching(self):
        clock = Mock(monotonic=Mock(side_effect=[120, 151]))
        with patch("subprocess.Popen") as start, patch.dict(
                self.adapter["launch"].__globals__, time=clock, monitor=lambda *_: (False, True, "graphics")):
            start.return_value.returncode = 1
            self.adapter["launch"]("effectcraft", [])
            self.assertEqual(start.call_count, 1)
            self.assertEqual(start.call_args.kwargs["env"]["WGPU_BACKEND"], "vulkan")
        self.assertNotIn("WGPU_BACKEND", self.adapter["graphics"]("effectcraft")[1])

    def test_filmcraft_preview_diagnostic_is_bounded_and_independent_of_exit(self):
        tag = b"ERROR [main] filmcraft_ui_egui::app::gpu: "
        classify = self.adapter["filmcraft_fallback"]
        for event, cause in (
            (b"GPU compositor disabled (software rasterizer (llvmpipe, Cpu))", "software"),
            (b"GPU compositor disabled (Rgba16Float is not renderable)", "format"),
            (b"GPU compositor disabled: frame larger than the GPU's maximum texture size", "size"),
            (b"GPU compositor disabled: compositor panicked", "panic"),
            (b"GPU error, switching to the CPU compositor: Validation Error", "validation"),
            (b"GPU error, switching to the CPU compositor: VK_ERROR_OUT_OF_DEVICE_MEMORY", "memory"),
            (b"GPU error, switching to the CPU compositor: VK_ERROR_OUT_OF_DATE_KHR", "device"),
            (b"GPU compositor failed to initialise", "init"),
        ):
            self.assertEqual(classify(tag + event + b"\n"), cause)
            self.assertIsNone(classify(event))
        script = """
import os, time
os.write(2, b'ERROR [main] filmcraft_ui_egui::app::g')
time.sleep(.05)
os.write(2, b'pu: GPU error, switching to the CPU compositor: ')
time.sleep(.05)
os.write(2, b'Validation Error /home/private\\n')
os.write(2, b'ERROR [main] filmcraft_ui_egui::app::gpu: GPU compositor disabled: device error\\n')
"""
        with subprocess.Popen([sys.executable, "-c", script], stderr=subprocess.PIPE) as child:
            result = self.adapter["monitor"](child, Mock(), True)
        self.assertEqual(result, (False, True, "none"))
        self.assertEqual((self.root / "filmcraft.status").read_text(), "validation\n")

    def test_real_map_notice_and_bounded_error_stream(self):
        script = """
import os, socket, sys, time
from pathlib import Path
name = Path(sys.argv[1]) / f'ac-{os.getpid()}'
for _ in range(100):
    if name.exists(): break
    time.sleep(0.01)
with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
    sender.connect(str(name))
    sender.send(b'M')
sys.stderr.buffer.write(b'x' * 120000 + b'VK_ERROR_INVALID_EXTERNAL_HANDLE /home/private')
sys.exit(1)
"""
        on_map = Mock()
        with subprocess.Popen([sys.executable, "-c", script, self.root], stderr=subprocess.PIPE) as child:
            result = self.adapter["monitor"](child, on_map)
        self.assertEqual(result, (True, True, "graphics"))
        on_map.assert_called_once_with()
        self.assertFalse((self.root / f"ac-{child.pid}").exists())

    def test_retry_scope(self):
        for code, reason, mapped, observed, files, expected in (
                (1, "graphics", False, True, [], 2),
                (-signal.SIGSEGV, "signal", False, True, [], 2),
                (-signal.SIGKILL, "signal", False, True, [], 1),
                (1, "memory", False, True, [], 1),
                (1, "graphics", True, True, [], 1),
                (1, "graphics", False, False, [], 1),
                (1, "graphics", False, True, ["/home/private file;name"], 1),
                (0, "none", False, True, [], 1)):
            with self.subTest(code=code, reason=reason, mapped=mapped, files=files, observed=observed):
                with patch("subprocess.Popen") as start, patch.dict(
                        self.adapter["launch"].__globals__, monitor=lambda *_: (mapped, observed, reason)):
                    start.return_value.returncode = code
                    self.adapter["launch"]("photocraft", files)
                    self.assertEqual(start.call_count, expected)
                    self.assertEqual(start.call_args.args[0], ["/usr/bin/photocraft", *files])
                    if expected == 2:
                        self.assertNotIn("LIBGL_ALWAYS_SOFTWARE", start.call_args.kwargs["env"])
                        self.assertEqual(self.status.read_text(), f"photocraft gpu-retry failed {code} {reason}\n")
                    self.assertNotIn("private", self.status.read_text())


class CutefishGpuStartup(unittest.TestCase):
    def test_gpu_retries_and_publication(self):
        # Exercise the real shell decisions with deterministic driver results.
        # The desktop jobs separately exercise actual EGL and Wayland pixels.
        source = Path(__file__).with_name("desktop.sh").read_text()

        def section(start, end):
            i = source.index(start)
            return source[i:source.index(end, i)] + "\n"

        script = r"""
set -eu
VK_DRIVER_FILES=/tmp/guest-vk.json
vkcube() { :; }
hardware_vk() { return 0; }
probe_vk() {
    vk_buffer=shm
    case "$MESA_VK_WSI_DEBUG" in
        noshm|noshm,linear)
            echo "vk-$MESA_VK_WSI_DEBUG" >> calls
            if [ "$fault" = vk ]; then return 1; fi
            if [ "$fault" = no-shm ]; then vk_buffer=dmabuf; fi
            return 0 ;;
    esac
    echo "vk-${MESA_SHADER_CACHE_DISABLE:-normal}" >> calls
    case "$fault" in
      vk|alternate) return 1 ;;
      transient|cold-blank) [ "${MESA_SHADER_CACHE_DISABLE:-}" = true ] ;;
    esac
}
timeout() {
    if [ "$4" = ./luminux-client-vk ]; then
        case "$fault:$MESA_VK_WSI_DEBUG" in
            vk-pixels:sw,noshm|vk-pattern:*) return 10 ;;
        esac
        echo hardware
        return
    fi
    [ "$GALLIUM_DRIVER" = zink ] && [ -z "${LIBGL_ALWAYS_SOFTWARE:-}" ] || return 7
    case "$MESA_VK_WSI_DEBUG" in
        noshm|noshm,linear)
            echo "egl-$MESA_VK_WSI_DEBUG" >> calls
            [ -z "${ZINK_DEBUG:-}${MESA_SHADER_CACHE_DISABLE:-}" ] || return 7
            if [ "$fault" = "$MESA_VK_WSI_DEBUG" ] || [ "$fault" = alternate ] || [ "$fault" = vk-pixels ]; then echo zink; return 0; fi
            return 10 ;;
    esac
    echo "egl-${ZINK_DEBUG:-normal}" >> calls
    case "$fault" in
        noshm|noshm,linear|no-shm|permanent|cold-blank|adreno-blank) return 10 ;;
        cpu-blank) echo unverified; return 10 ;;
    esac
    if [ "$fault" = blank ] && [ -z "${ZINK_DEBUG:-}" ]; then return 10; fi
    if [ "$fault" = cpu ]; then echo unverified; else echo zink; fi
}
start_nested() {
    echo "$cf_mode-$cf_reason" >> calls
    [ "$fault" != shell ] && { [ "$fault" != first ] || [ "$cf_reason" = synchronized ]; }
}
stop_attempt() { echo stop >> calls; }
"""
        script += section("cf_gpu_required=no", "vk_wsi=xcb")
        script += section("enable_zink() {", "probe_zink() (")
        script += section("probe_client_frames() {", "\n\nif [")
        script += section("  cf_mode=software", "  start_nested() {")
        script += section("  start_gpu_shell() {", '  echo "Cutefish client probes:')
        normal = "zink-verified vk-normal egl-normal"
        sync = "egl-flushsync,noreorder"
        retry = normal + " vk-true " + sync
        wsi = retry + " vk-noshm egl-noshm"
        linear = wsi + " vk-noshm,linear egl-noshm,linear"
        for fault, code, decision, calls in (
                ("none", 0, "xclipse zink", normal),
                ("first", 0, "xclipse zink", "zink-verified stop zink-synchronized vk-normal egl-normal"),
                ("shell", 92, None, "zink-verified stop zink-synchronized stop"),
                ("outer", 91, None, ""),
                ("vk", 91, None, "zink-verified vk-normal vk-true vk-noshm vk-noshm,linear stop"),
                ("alternate", 0, "xclipse zink-wsi", "zink-verified vk-normal vk-true vk-noshm egl-noshm"),
                ("cold-blank", 0, "xclipse zink-cold-unverified",
                 "zink-verified vk-normal vk-true " + sync + " vk-noshm egl-noshm vk-noshm,linear egl-noshm,linear"),
                ("transient", 0, "adreno zink-sync", "zink-verified vk-normal vk-true " + sync),
                ("blank", 0, "xclipse zink-sync", retry),
                ("vk-pixels", 0, "xclipse zink-wsi", wsi),
                ("vk-pattern", 0, "xclipse zink", linear),
                ("noshm", 0, "xclipse zink-wsi", wsi),
                ("noshm,linear", 0, "xclipse zink-linear", linear),
                ("permanent", 0, "xclipse zink-unverified", linear),
                ("no-shm", 0, "xclipse zink-unverified", retry + " vk-noshm vk-noshm,linear"),
                ("adreno-blank", 0, "adreno zink-unverified", retry),
                ("cpu", 93, None, linear + " stop"),
                ("cpu-blank", 93, None, linear + " stop"),
                ("disabled", 0, "software disabled", "software-disabled"),
                ("off", 0, "xclipse zink-off", "software-zink-off vk-normal")):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for suffix in ("so", "json"):
                    (root / ("guest-vk." + suffix)).write_text("fixture")
                (root / "calls").touch()
                driver = "adreno" if fault in ("outer", "transient", "adreno-blank") else "xclipse"
                env = dict(fault=fault, gpu="off" if fault == "disabled" else "auto", native_cutefish="on",
                           vk_choice=driver, vk_status="unavailable" if fault == "outer" else driver,
                           zink="off" if fault == "off" else "on", LIBGL_ALWAYS_SOFTWARE="1")
                result = subprocess.run(["/bin/sh", "-c", script.replace("/tmp/", "./")], cwd=root, env=env,
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual((root / "calls").read_text().splitlines(), calls.split())
                report = root / "clients.status"
                if code:
                    self.assertTrue((root / f"cutefish-gpu-{code}").is_dir())
                    self.assertFalse(report.exists())
                else:
                    self.assertEqual(report.read_text(), decision + "\n")
                    if fault != "disabled":
                        self.assertEqual((root / "clients.vk").read_text(),
                                         ("unverified" if fault == "vk-pattern" else "hardware") + "\n")

    def test_compositor_loss_is_not_logout(self):
        source = Path(__file__).with_name("desktop.sh").read_text()
        begin = source.index('  while kill -0 "$server" 2>/dev/null && kill -0 "$nested"')
        script = "set -eu\n"
        for name in ("gpu_start_failed", "cutefish_logout"):
            start = source.index(name + "() {")
            script += source[start:source.index("\n}", start) + 2] + "\n"
        # Keep the bridge alive while the real shell dispatch reaps its
        # child. A clean exit alone should take the logout path.
        script += '(exit "$code") &\nnested=$!\n'
        script += source[begin:source.index("\nfi\n", begin)]
        for code in (0, 92, 1):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                with subprocess.Popen(["sleep", "15"]) as bridge:
                    try:
                        result = subprocess.run(["/bin/sh", "-c", script.replace("/tmp/", "./")],
                                                cwd=folder, env=dict(server=str(bridge.pid), code=str(code)),
                                                capture_output=True, text=True, timeout=5)
                        self.assertEqual(result.returncode, code, result.stderr)
                        self.assertEqual("Cutefish logged out." in result.stdout, code == 0)
                        self.assertEqual((Path(folder) / "cutefish-gpu-92").is_dir(), code == 92)
                        if code == 0:
                            self.assertEqual(bridge.wait(timeout=2), -signal.SIGTERM)
                        else:
                            self.assertIsNone(bridge.poll())
                    finally:
                        if bridge.poll() is None:
                            bridge.terminate()


if __name__ == "__main__":
    unittest.main()
