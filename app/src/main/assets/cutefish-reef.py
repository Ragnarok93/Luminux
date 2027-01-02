#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged macOS bundle handler for Cutefish on Debian ARM64."""
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

from darwin_bundle import BundleError, identify, mac_arm64, restore_links, validate
import darwin_runtime

REEF = Path("/usr/bin/reef")
APPS = Path.home() / "Applications"
LIMIT = 2 * 1024**3
ICD = Path("/tmp/guest-vk.json")


class AlreadyInstalled(BundleError):
    def __init__(self, app):
        super().__init__(f"{app.name} is already in Applications. Open the existing copy or move it aside to import this one.")
        self.app = app


def check_destination(path):
    if not os.path.lexists(path):
        return
    if not path.is_symlink():
        try:
            validate(path)
        except (BundleError, OSError):
            pass
        else:
            raise AlreadyInstalled(path)
    raise BundleError("A file or invalid app already has this name in Applications. Move it aside in Files and retry.")


def report(state, route="none"):
    # No filenames, private paths or application logs in Android diagnostics.
    try:
        with tempfile.NamedTemporaryFile(dir="/tmp", delete=False) as f:
            f.write(f"{state} {route}\n".encode("ascii"))
        os.replace(f.name, "/tmp/reef.status")
    except OSError:
        pass


def graphics(force_cpu=False):
    env = os.environ.copy()
    wsi = env.pop("MESA_VK_WSI_DEBUG", None)
    vendor = env.pop("__EGL_VENDOR_LIBRARY_FILENAMES", None)
    # Use Reef's matching distribution toolkit, never the private shell's ABI.
    for key in ("LD_LIBRARY_PATH", "LD_PRELOAD", "LUMINUX_REQUIRE_ZINK", "EGL_PLATFORM",
                "MESA_LOADER_DRIVER_OVERRIDE", "GALLIUM_DRIVER", "LIBGL_KOPPER_DRI2",
                "LIBGL_ALWAYS_SOFTWARE", "NODEVICE_SELECT", "VK_DRIVER_FILES",
                "VK_ICD_FILENAMES", "VK_ADD_DRIVER_FILES", "__EGL_VENDOR_LIBRARY_DIRS", "D3D_ALWAYS_SOFTWARE"):
        env.pop(key, None)
    gpu = env.get("LUMINUX_REEF_GPU")
    native_gpu = (env.get("WAYLAND_DISPLAY") == "cutefish-0"
                  and env.get("LUMINUX_CLIENT_GL") in ("zink", "unverified"))
    # Keep the GPU request on an inconclusive probe. The launch status says
    # requested and leaves the session verification result untouched.
    if not force_cpu and gpu in ("adreno", "xclipse") and (native_gpu or env.get("LUMINUX_REEF_GL") == "zink"):
        if not ICD.is_file() or not ICD.with_suffix(".so").is_file():
            return gpu, None
        env.update(VK_DRIVER_FILES=str(ICD), VK_ICD_FILENAMES=str(ICD), NODEVICE_SELECT="1",
                   MESA_VK_WSI_DEBUG="sw,noshm" if gpu == "xclipse" else "sw")
        env.update(GALLIUM_DRIVER="zink", MESA_LOADER_DRIVER_OVERRIDE="zink", LIBGL_KOPPER_DRI2="true")
        if native_gpu and vendor == "/tmp/luminux-egl.json":
            env["__EGL_VENDOR_LIBRARY_FILENAMES"] = vendor
        if gpu == "xclipse" and native_gpu and wsi in ("noshm", "noshm,linear"):
            env["MESA_VK_WSI_DEBUG"] = wsi
        return gpu, env
    env["LIBGL_ALWAYS_SOFTWARE"] = "1"
    software = next(Path("/usr/share/vulkan/icd.d").glob("lvp*.json"), None)
    env["VK_ICD_FILENAMES"] = env["VK_DRIVER_FILES"] = str(software or "/dev/null")
    return "software", env


@contextmanager
def seven_zip(action, path, *args):
    # Keep untrusted disk image paths away from the filesystem. Never ask
    # 7-Zip to create files, restore symlinks or mount an image.
    if not Path("/usr/bin/7z").is_file():
        raise BundleError("Install 7zip from the App Store to import disk images.")
    command = ["/usr/bin/timeout", "-k", "3", "240", "/usr/bin/7z", action,
               "-sccUTF-8", "-spd", "-ssc", "-sns-", *args, "--", str(path)]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        try:
            yield process.stdout
        finally:
            process.stdout.close()
        if process.wait():
            raise BundleError("Cannot read this disk image. Try a ZIP or an extracted .app.")


def image_records(path):
    limit = 16 * 1024**2
    with seven_zip("l", path, "-slt", "-ba") as stream:
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise BundleError("The disk image contains too many items.")
    # HFS+ often ends the listing with "Method = ". The space after
    # '=' is part of the delimiter even when the property has no value.
    listing = data.decode("utf-8").replace("\r\n", "\n").strip("\n")
    if not listing:
        raise BundleError("This image is empty or uses an unsupported disk format.")
    for block in listing.split("\n\n"):
        fields = {}
        for row in block.split("\n"):
            key, separator, value = row.partition(" = ")
            if not separator or key in fields:
                raise BundleError("Unsupported disk image listing.")
            fields[key] = value
        # Extraction with -so emits the selected files in item order.
        mode = fields.get("Mode", "") or fields.get("Attributes", "")
        if fields.get("Folder") == "+" or mode.startswith(("D", "d")):
            continue
        if "Path" not in fields or not fields.get("Size", "").isdigit():
            raise BundleError("Unsupported disk image. Download the ZIP version instead.")
        yield fields["Path"], int(fields["Size"]), mode.startswith("l") or " lrwx" in mode, None


def unpack(records, stage, source, stream=None, progress=None):
    candidates = []
    paths = set()
    byte_count = 0
    bundle = None
    for name, size, symlink, member in records:
        parts = name.split("/")
        if ("\\" in name or len(parts) > 96 or any(p in ("", ".", "..") for p in parts)
                or any(ord(c) < 32 for c in name)):
            raise BundleError("Unsafe archive path.")
        if parts[0] == "__MACOSX":
            continue
        index = next((i for i, p in enumerate(parts) if p.endswith(".app")), None)
        if index is None or index == len(parts) - 1:
            continue
        root = "/".join(parts[:index+1])
        if bundle and bundle != root:
            raise BundleError("Several apps found. Select one extracted .app instead.")
        bundle = root
        target = stage.joinpath(*parts[index:])
        byte_count += size
        if byte_count > LIMIT or len(paths) >= 50000 or (symlink and size > 4096):
            raise BundleError("App exceeds the 2 GiB or 50,000 file import limit.")
        if target in paths:
            raise BundleError("Duplicate entries in this archive.")
        paths.add(target)
        candidates.append((target, size, symlink, member))
    if not candidates:
        raise BundleError("No Mac app found. Try a ZIP or an extracted .app.")
    app = stage / Path(bundle).name
    destination = stage.parent / app.name
    check_destination(destination)
    if shutil.disk_usage(stage).free < byte_count + 512 * 1024**2:
        raise BundleError("Free up storage before importing this Mac app.")
    completed = 0
    previous = -1
    pending = []
    # Write only new regular files in an empty private directory.
    with source(bundle) as opened:
        for target, size, symlink, member in candidates:
            target.parent.mkdir(parents=True, exist_ok=True)
            with (stream(member) if stream else nullcontext(opened)) as inp:
                if symlink:
                    link = inp.read(size)
                    if len(link) != size or not link:
                        raise BundleError("Unsafe framework link.")
                    # 7-Zip reports the APFS link's terminating NUL in
                    # the item size. Consume it, never trim embedded NULs.
                    if member is None:
                        link = link.removesuffix(b"\0")
                    pending.append((target, os.fsdecode(link)))
                    completed += size
                    continue
                with target.open("xb") as out:
                    remaining = size
                    while remaining:
                        chunk = inp.read(min(remaining, 1024**2))
                        if not chunk:
                            raise BundleError("The archive is incomplete.")
                        out.write(chunk)
                        remaining -= len(chunk)
                        completed += len(chunk)
                        percent = 100 * completed // max(1, byte_count)
                        if progress and percent != previous:
                            progress(percent)
                            previous = percent
                if member is None or member.external_attr >> 16 & 0o111 or "MacOS" in target.parts:
                    target.chmod(0o700)
        if stream is None and opened.read(1):
            raise BundleError("Could not confirm the app contents.")
    restore_links(app, pending)
    validate(app)
    return app


def import_bundle(path, progress=None):
    APPS.mkdir(exist_ok=True)
    if APPS.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise BundleError("Choose an archive of up to 2 GiB and a local Applications directory.")
    with tempfile.TemporaryDirectory(prefix=".reef-", dir=APPS) as tmp:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                records = ((m.filename, m.file_size, stat.S_ISLNK(m.external_attr >> 16), m)
                           for m in archive.infolist() if not m.is_dir())
                app = unpack(records, Path(tmp), lambda _: nullcontext(), archive.open, progress)
        else:
            # Files may identify an Apple disk image by MIME without an extension.
            app = unpack(image_records(path), Path(tmp),
                         lambda folder: seven_zip("x", path, "-so", "-i!" + folder),
                         progress=progress)
        dest = APPS / app.name
        check_destination(dest)
        app.rename(dest)
        return dest


def show_frameworks(parent, path):
    from PyQt6.QtCore import QProcess
    from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout
    dialog = QDialog(parent)
    dialog.setWindowTitle("Mac app frameworks")
    dialog.resize(490, 340)
    layout = QVBoxLayout(dialog)
    details = QPlainTextEdit(dialog)
    details.setReadOnly(True)
    details.setPlainText("Reading the ARM64 executable…")
    layout.addWidget(details)
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    # Use the same read-only operation offered to other desktops, off the
    # event loop. No runtime, guest app or dynamic library is loaded.
    task = QProcess(dialog)
    def complete(code, _):
        result = task.readAllStandardOutput() if code == 0 else task.readAllStandardError()
        details.setPlainText(bytes(result).decode("utf-8", "replace").strip() if code in (0, 1)
                             else "Could not inspect this Mac app.")
    task.finished.connect(complete)
    task.errorOccurred.connect(lambda _: details.setPlainText("Could not inspect this Mac app."))
    task.start(sys.executable, [darwin_runtime.__file__, "inspect", str(path)])
    dialog.exec()
    if task.state() != QProcess.ProcessState.NotRunning:
        task.kill()
        task.waitForFinished(1000)


def chooser(self_test=False, archive=None):
    from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
    from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                                 QLabel, QListWidget, QProgressBar, QPushButton, QVBoxLayout)

    class Import(QThread):
        progress = pyqtSignal(int)

        def run(self):
            self.result = self.error = None
            try:
                self.result = import_bundle(self.path, self.progress.emit)
            except AlreadyInstalled as exc:
                self.result = exc.app
                self.error = str(exc)
            except BundleError as exc:
                self.error = str(exc)
            except (zipfile.BadZipFile, EOFError, UnicodeError):
                self.error = "This archive is incomplete or invalid. Check that the download finished."
            except OSError:
                self.error = "Import failed. Check available space and write access to Applications."
            except Exception:
                self.error = "Could not import this archive. Try an extracted .app folder."

    class Window(QDialog):
        def reject(self):
            if not worker.isRunning():
                super().reject()

    dialog = Window()
    dialog.setWindowTitle("Reef")
    dialog.resize(580, 460)
    box = QVBoxLayout(dialog)
    box.setContentsMargins(22, 18, 22, 20)
    box.setSpacing(10)
    heading = QLabel("Mac applications")
    heading.setStyleSheet("font-size: 20px; font-weight: 600")
    box.addWidget(heading)
    description = QLabel("Apple silicon and Universal apps in ~/Applications")
    box.addWidget(description)
    apps = QListWidget()
    apps.setAccessibleName("Installed Mac apps")
    apps.setStyleSheet("QListWidget {border-radius: 12px; padding: 6px} QListWidget::item {padding: 6px}")
    box.addWidget(apps, 1)
    status = QLabel()
    status.setTextFormat(Qt.TextFormat.PlainText)
    status.setWordWrap(True)
    status.setMinimumHeight(35)
    box.addWidget(status)
    meter = QProgressBar()
    meter.setAccessibleName("Mac app import progress")
    meter.hide()
    box.addWidget(meter)
    runtime = QComboBox()
    runtime.setAccessibleName("Mac app runtime")
    route_row = QHBoxLayout()
    box.addLayout(route_row)
    route_row.addWidget(runtime, 1)
    manage = QPushButton()
    manage.setMinimumHeight(34)
    manage.setAutoDefault(False)
    route_row.addWidget(manage)
    if reef_installed():
        runtime.addItem("Reef", "reef")
    if darwin_runtime.DARLING.is_file():
        runtime.addItem("Darling (experimental)", "darling")
    manage.setVisible(darwin_runtime.DARLING.is_file() or os.environ.get("LUMINUX_CATALOG_INSTALL") == "1")
    manage.setText("Test Darling" if darwin_runtime.DARLING.is_file() else "Set up Darling…")
    runtime.setVisible(runtime.count() > 0)
    route, _ = graphics()
    label = {"adreno": "Adreno", "xclipse": "Xclipse"}.get(route)
    gpu_label = QLabel(f"Graphics · Zink over {label} Vulkan requested")
    if label and os.getenv("LUMINUX_CLIENT_GL") == "unverified":
        gpu_label.setText(gpu_label.text() + " · App frames unverified")
    box.addWidget(gpu_label)
    software = QCheckBox("Use software rendering for this launch" if label else "Software rendering · Hardware Zink unavailable")
    software.setChecked(route == "software")
    software.setEnabled(route != "software")
    box.addWidget(software)
    def update_runtime():
        use_reef = runtime.currentData() == "reef"
        gpu_label.setVisible(use_reef and bool(label))
        software.setVisible(use_reef)
    runtime.currentIndexChanged.connect(update_runtime)
    update_runtime()
    row = QHBoxLayout()
    box.addLayout(row)
    buttons = []
    for text in ("Import ZIP or DMG", "Choose .app", "Frameworks", "Open"):
        button = QPushButton(text)
        buttons.append(button)
        button.setMinimumHeight(34)
        row.addWidget(button)
        button.setAutoDefault(False)
    load, choose, inspect, run = buttons
    run.setDefault(True)
    run.setStyleSheet("QPushButton {background:#0964d4;color:white;border-radius:14px;"
                      "font-weight:600;padding:0 22px} QPushButton:disabled {background:#858995}")
    worker = Import(dialog)
    dialog.chosen = None

    def selected_app(index):
        ok = index >= 0 and not worker.isRunning()
        run.setEnabled(ok and runtime.count() > 0)
        choose.setEnabled(not worker.isRunning() and runtime.count() > 0)
        inspect.setEnabled(ok)

    class Test(QThread):
        passed = False
        message = "Could not start the ARM64 test."

        def run(self):
            try:
                self.message = darwin_runtime.device_test()
                self.passed = True
            except (BundleError, darwin_runtime.RuntimeUnavailable) as exc:
                self.message = str(exc)
            except OSError:
                pass

    def manage_darling():
        if not darwin_runtime.DARLING.is_file():
            from darwin_setup import setup
            try:
                darwin_runtime.check_identity()
            except darwin_runtime.RuntimeUnavailable as exc:
                status.setText(str(exc))
                return
            if not setup(dialog):
                return
            if not darwin_runtime.DARLING.is_file():
                status.setText("Darling is unavailable. End the desktop session and try again.")
                return
            if runtime.findData("darling") < 0:
                runtime.addItem("Darling (experimental)", "darling")
            runtime.show()
            manage.setText("Test Darling")
            selected_app(apps.currentRow())
            status.setText("Darling installed. Choose Test Darling to check this desktop.")
            return
        from PyQt6.QtCore import QEventLoop
        from PyQt6.QtWidgets import QMessageBox
        class Testing(QDialog):
            def reject(self):
                pass
        notice = Testing(dialog)
        notice.setWindowTitle("Testing Darling")
        progress = QVBoxLayout(notice)
        progress.addWidget(QLabel("Running Luminux’s ARM64 test twice. First launch may take a few minutes."))
        wait = QProgressBar()
        wait.setRange(0, 0)
        progress.addWidget(wait)
        task = Test()
        loop = QEventLoop()
        task.finished.connect(loop.quit)
        notice.setModal(True)
        notice.show()
        task.start()
        loop.exec()
        task.wait()
        notice.accept()
        notice.deleteLater()
        report("darling-tested" if task.passed else "darling-test-failed")
        status.setText(task.message)
        (QMessageBox.information if task.passed else QMessageBox.warning)(dialog, "Darling", task.message)

    def refresh(selected=None):
        apps.clear()
        paths = sorted((p for p in APPS.glob("*.app") if p.is_dir()), key=lambda p: p.name.casefold())
        apps.addItems([p.name for p in paths])
        if paths and (not selected or selected in paths):
            apps.setCurrentRow(paths.index(selected) if selected else 0)
        selected_app(apps.currentRow())
        if not runtime.count():
            status.setText("Set up Darling here or install Reef from the App Store to run Mac apps.")
        elif not paths:
            status.setText("Choose an extracted .app folder or import a Mac app from a ZIP or supported disk image.")
        elif selected:
            status.setText("Imported into Applications. Only open apps you trust. They can access your Linux files.")
        else:
            status.setText("Only open apps you trust. They can access your Linux files.")

    def show_progress(percent):
        meter.setRange(0, 100)
        meter.setValue(percent)
        if percent == 100:
            status.setText("Checking the Mac app and its framework links…")

    def done():
        meter.hide()
        manage.setEnabled(True)
        for button in buttons:
            button.setEnabled(True)
        apps.setEnabled(True)
        refresh(worker.result)
        if worker.error:
            report("existing" if worker.result else "import-failed")
            status.setText(worker.error)
            # Never leave an unrelated app selected after a failed import.
            if not worker.result:
                apps.setCurrentRow(-1)
        else:
            report("imported")
            status.setText(f"Imported {worker.result.name}. Choose Open to run it only if you trust its source.")
        if run.isEnabled():
            run.setFocus()

    def start_import(path):
        if worker.isRunning():
            return
        for button in buttons:
            button.setEnabled(False)
        apps.setEnabled(False)
        manage.setEnabled(False)
        report("importing")
        status.setText(f"Checking and importing {path.name} into Applications…")
        meter.setRange(0, 0)
        meter.show()
        worker.path = path
        worker.start()

    def extract():
        chosen, _ = QFileDialog.getOpenFileName(dialog, "Import a Mac application", str(Path.home()),
                                                 "Mac app archives (*.[zZ][iI][pP] *.[dD][mM][gG]);;All files (*)")
        if chosen:
            start_import(Path(chosen))

    def open_app():
        if runtime.count() and apps.currentItem() and not worker.isRunning():
            dialog.chosen = APPS / apps.currentItem().text()
            dialog.accept()

    def select():
        folder = QFileDialog.getExistingDirectory(dialog, "Choose a .app folder", str(Path.home()))
        if folder:
            dialog.chosen = Path(folder)
            dialog.accept()

    apps.currentRowChanged.connect(selected_app)
    manage.clicked.connect(manage_darling)
    refresh()
    worker.progress.connect(show_progress)
    worker.finished.connect(done)
    load.clicked.connect(extract)
    choose.clicked.connect(select)
    inspect.clicked.connect(lambda: show_frameworks(dialog, APPS / apps.currentItem().text()))
    run.clicked.connect(open_app)
    apps.itemDoubleClicked.connect(open_app)
    if archive is not None:
        QTimer.singleShot(0, lambda: start_import(archive))
    if self_test:
        def check():
            dialog.checked = (dialog.isVisible() and choose.isEnabled() == bool(runtime.count()) and load.isEnabled()
                              and software.isChecked() == (route == "software"))
            dialog.reject()
        QTimer.singleShot(500, check)
    dialog.exec()
    if self_test:
        if not getattr(dialog, "checked", False):
            raise RuntimeError("Reef chooser did not open correctly")
        print("Verified Reef chooser and close", route, flush=True)
    return dialog.chosen, software.isChecked(), runtime.currentData()


def reef_command(path, documents):
    name, identifier = identify(path)
    argv0 = REEF
    if os.environ.get("LUMINUX_PIDS", "proot") == "proot":
        # Linux normally exposes the app-specific launcher path via AT_EXECFN.
        # PRoot uses argv[0] instead. Preserve the expected name so Reef does
        # not keep restarting itself. Always execute the installed /usr/bin/reef.
        argv0 = Path.home() / ".local/share/cutefish-reef/bin" / name
    args = [str(argv0), str(path.absolute())]
    args.extend(str(Path(p).absolute()) for p in documents if p.startswith("/") and Path(p).exists())
    return args, identifier


def missing_framework(output):
    match = re.search(rb"(?m)^reef: library not loaded: /System/Library/(?:Private)?Frameworks/"
                      rb"([A-Za-z0-9_+-]{1,72}\.framework)/", output)
    return match.group(1).decode("ascii") if match else None


def framework_absent(path, framework, env):
    # Dismissing Reef's startup error can return zero. Cross-check that
    # specific loader error with Reef's dependency scan in the worker.
    # This does not launch the Mac app again or pass any documents.
    command = ["/usr/bin/timeout", "-k", "1", "12", str(REEF), "--list-missing", path]
    try:
        with subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as check:
            report = check.stdout.read(1024 * 1024 + 1)
            if len(report) > 1024 * 1024 or check.wait() not in (0, 1):
                return False
    except OSError:
        return False
    header = re.search(rb"(?m)^absent libraries: [1-9][0-9]*\n", report)
    if not header:
        return False
    section = report[header.end():].partition(b"\n\n")[0]
    pattern = rb"(?m)^[ \t]+/System/Library/(?:Private)?Frameworks/" + re.escape(framework.encode("ascii"))
    return re.search(pattern + rb"/[^\n]+: not found$", section) is not None


def launch_status(result, prefix, args, env, problems):
    if problems is not None and result >= 0 and (framework := missing_framework(prefix)):
        if result or (b"\n  referenced from " + os.fsencode(args[1]) + b"/Contents/" in prefix
                      and framework_absent(args[1], framework, env)):
            problems.append(framework)
            return result or 1
    return result


def run_reef(args, env, problems=None):
    from PyQt6.QtCore import QEventLoop, QThread

    class Run(QThread):
        result = 1

        def run(self):
            try:
                with subprocess.Popen(args, executable=str(REEF), env=env, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
                    # Drain diagnostics without retaining application logs or
                    # waiting on a detached child's inherited descriptor.
                    prefix = bytearray()
                    poll = select.poll()
                    poll.register(proc.stderr, select.POLLIN)
                    while True:
                        if poll.poll(200):
                            data = os.read(proc.stderr.fileno(), 16384)
                            if not data:
                                break
                            prefix.extend(data[:65536 - len(prefix)])
                        if proc.poll() is not None:
                            break
                    self.result = launch_status(proc.wait(), prefix, args, env, problems)
            except OSError:
                pass

    # Keep Wayland dispatching while Reef is active, including a possible
    # second launch after an explicit software retry.
    task = Run()
    loop = QEventLoop()
    task.finished.connect(loop.quit)
    task.start()
    loop.exec()
    task.wait()
    return task.result


def framework_error(identifier, framework):
    from PyQt6.QtCore import QProcess
    from PyQt6.QtWidgets import QMessageBox

    message = (f"This Mac app needs {framework}, which this version of Reef could not load. "
               "Changing graphics settings won’t provide the missing macOS framework.")
    # Only this launch can authorize an offer. Never remember an incompatibility
    # across app, framework or Reef updates, or infer one from a folder name.
    store = "/tmp/luminux-store"
    if identifier != "org.libreoffice.script" or not os.access(store, os.X_OK):
        QMessageBox.information(None, "Reef compatibility", message)
        return
    dialog = QMessageBox(QMessageBox.Icon.Information, "Reef compatibility", message)
    dialog.setInformativeText("You can look for ARM64 Linux versions of LibreOffice in the App Store. "
                              "Reef will try the Mac app again next time.")
    find = dialog.addButton("Find Linux LibreOffice", QMessageBox.ButtonRole.ActionRole)
    close = dialog.addButton(QMessageBox.StandardButton.Close)
    dialog.setDefaultButton(close)
    dialog.setEscapeButton(close)
    dialog.exec()
    if dialog.clickedButton() == find:
        # Never pass app-supplied arguments or documents to a different app.
        started, _ = QProcess.startDetached(store, ["--reef-libreoffice"])
        if not started:
            QMessageBox.warning(None, "Reef", "Could not open the App Store. Search for LibreOffice there.")


def launch(path, documents, force_cpu):
    from PyQt6.QtWidgets import QMessageBox
    try:
        args, identifier = reef_command(path, documents)
    except Exception as exc:
        report("unsupported")
        QMessageBox.warning(None, "Reef", str(exc) if isinstance(exc, BundleError) else "Invalid Mac app bundle.")
        return 1
    while True:
        route, env = graphics(force_cpu)
        if env is None:
            report("failed", route)
            QMessageBox.warning(None, "Reef", "The session GPU driver is missing. Restart the desktop.")
            return 1
        report("launching", route)
        problems = []
        result = run_reef(args, env, problems)
        if result == 0:
            report("closed", route)
            return 0
        if result > 0 and problems:
            report("framework")
            framework_error(identifier, problems[0])
            return 1
        report("failed", route)
        if route == "software":
            QMessageBox.warning(None, "Reef", "Reef could not run this Mac app. Check for updates in the App Store. "
                                "Some apps require macOS features that Reef doesn’t support.")
            return 1
        answer = QMessageBox.question(None, "Reef", "The app stopped with an error. Try again with software rendering?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return 1
        force_cpu = True


def reef_installed():
    return REEF.is_file() and os.access(REEF, os.X_OK)


def launch_darling(path):
    from PyQt6.QtCore import QEventLoop, QThread
    from PyQt6.QtWidgets import QMessageBox

    class Launch(QThread):
        message = "Darling could not run this Mac app."
        result = 1

        def run(self):
            try:
                command, env = darwin_runtime.launch_command(path)
                report("darling-launching")
                self.result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
            except (BundleError, darwin_runtime.RuntimeUnavailable) as error:
                self.message = str(error)
            except OSError:
                pass

    task = Launch()
    loop = QEventLoop()
    task.finished.connect(loop.quit)
    task.start()
    loop.exec()
    task.wait()
    report("darling-failed" if task.result else "darling-closed")
    if task.result:
        QMessageBox.warning(None, "Darling", task.message)
    return task.result


def main(args):
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication(["luminux-reef"])
    app.setDesktopFileName("cutefish-reef")
    app.setQuitOnLastWindowClosed(False)
    if args == ["--self-test"]:
        chooser(True)
        return 0
    if not reef_installed() and not darwin_runtime.DARLING.is_file() and os.environ.get("LUMINUX_CATALOG_INSTALL") != "1":
        report("missing")
        QMessageBox.information(None, "Reef", "Install Reef from the Cutefish App Store to open Mac applications.")
        return 1
    archive = None
    if args:
        from PyQt6.QtCore import QUrl
        source = args[0]
        if source.startswith("file:"):
            url = QUrl(source)
            source = url.toLocalFile() if not url.host() or url.host() == "localhost" else ""
        if not source or source.startswith("-") or "://" in source:
            report("unsupported")
            QMessageBox.warning(None, "Reef", "Choose a local Mac disk image, ZIP, or .app folder.")
            return 1
        selected = Path(source).absolute()
        if selected.is_dir() or selected.suffix == ".app":
            if not reef_installed():
                if darwin_runtime.DARLING.is_file() and len(args) == 1:
                    answer = QMessageBox.question(None, "Mac applications",
                        "Open this app with experimental Darling? Only open applications you trust. "
                        "They can access your Linux files.",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No)
                    return launch_darling(selected) if answer == QMessageBox.StandardButton.Yes else 0
                QMessageBox.information(None, "Mac applications",
                                        "Use the Reef chooser to set up Darling. Opening documents requires Reef.")
                return 1
            return launch(selected, args[1:], False)
        archive = selected
    # Archives always end at the chooser. Importing is not permission to
    # execute a downloaded application or forward the remaining arguments.
    path, force_cpu, runtime = chooser(archive=archive)
    if path and runtime == "darling":
        return launch_darling(path)
    return launch(path, [], force_cpu) if path else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
