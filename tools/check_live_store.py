"""ARM64 Actions peer for live, app-UID Cutefish package operations."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time


def live_store_test(session, runtime, operation):
    assets = Path(__file__).parent
    root = Path(os.environ["TEST_ROOT"])
    windows = operation == "install-hangover-wine"
    app = root / ("usr/bin/wine" if windows else "usr/lib/libreoffice/program/soffice.bin")
    index = root / "opt/luminux-cutefish/current/store/debian.sqlite3"
    repair = operation == "install-libreoffice-gtk3"
    if repair:
        app = root / "usr/lib/libreoffice/program/libvclplug_gtk3lo.so"
    assert os.getuid() != 0 and operation in ("install-libreoffice-gtk3","install-libreoffice-writer", "check", "install-hangover-wine")
    assert app.is_file() == (operation == "check")
    original = index.stat()
    process = ["pgrep", "-u", str(os.getuid()), "-f", r"/luminux-store( |$)"]
    before = subprocess.check_output(process).split()
    assert before
    seq = 40 if repair else 20 if operation.startswith("install-") else 30

    def report(number, phase):
        temporary = session / ".store-status"
        temporary.write_text(f"{number} {operation} {phase} off\n")
        temporary.replace(session / "luminux-store.status")

    report(seq - 1, "refresh")
    with tempfile.TemporaryDirectory() as private:
        stage = Path(private)
        for source in ("luminux-apt.so", "cutefish-store.py"):
            shutil.copyfile(assets / source, stage / source)
        args = [assets / "proot", "--kill-on-exit", "-0", "-r", root, "-w", "/", "-b", private + ":/tmp"]
        for mount in ("proc", "dev/null", "dev/zero", "dev/random", "dev/urandom", "dev/ptmx", "dev/pts"):
            args.extend(["-b", "/" + mount])
        script = (assets / "apt.sh").read_text() + '\nlive_store "$1"\n'
        if not repair:
            script=script.replace('set -- "$@" libreoffice-gtk3:arm64',':')
        args.extend(["/usr/bin/env", "-i", "HOME=/home/luminux", "SHELL=/bin/sh",
                     "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                     "LANG=C.UTF-8", "/bin/sh", "-ec", script, "live-store-test", operation])
        result = subprocess.run(args, timeout=480 if windows else 420, stdout=subprocess.PIPE, text=True,
                                env=dict(os.environ, PROOT_LOADER=str(assets / "loader")))
        print(result.stdout, flush=True)
        result.check_returncode()
        phases = [line for line in result.stdout.splitlines() if line.startswith("LUMINUX_STORE_")]
        expected = ["LUMINUX_STORE_REFRESH", "LUMINUX_STORE_INDEX"]
        if windows:
            expected.insert(1, "LUMINUX_STORE_WINDOWS")
            assert "Verified Hangover " in result.stdout
            assert (root / "var/lib/luminux-windows/managed").is_file()
        elif operation.startswith("install-libreoffice-"):
            expected.insert(1, "LUMINUX_STORE_INSTALL")
            assert "Verified "+operation[8:]+" " in result.stdout
        else:
            expected.insert(1, "LUMINUX_STORE_REEF")
            if (root / "var/lib/luminux-windows/managed").exists():
                expected.insert(2, "LUMINUX_STORE_WINDOWS")
        assert phases == expected, phases

    assert app.is_file() and original.st_ino != index.stat().st_ino
    assert set(before).intersection(subprocess.check_output(process).split())
    report(seq, "done")
    time.sleep(1)
    print("Verified live", operation, "with unchanged Store PID and atomic catalog refresh", runtime, flush=True)
