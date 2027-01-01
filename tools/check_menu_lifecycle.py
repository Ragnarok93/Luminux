# SPDX-License-Identifier: GPL-3.0-or-later
"""Test a real package removal and reinstall after the GUI session exits.

This uses only the disposable Actions guest prepared by check-profile.py.
No changes to the host package database, user's guest, or publisher files.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from statistics import median


def exercise(root, private):
    assert root == Path("/tmp/guest") and not root.is_symlink()
    assert (root / "var/lib/luminux-debs/geany").is_file()
    launcher = root / "usr/share/applications/geany.desktop"
    original = launcher.read_bytes()
    runner = ["proot/src/proot", "--kill-on-exit", "-r", root, "-w", "/", "-b", f"{private}:/tmp"]
    for member in ("proc", "dev/null", "dev/random", "dev/urandom", "dev/zero", "dev/ptmx", "dev/pts"):
        runner += ["-b", "/" + member]
    env = ["/usr/bin/env", "-i", "HOME=/home/luminux", "LANG=C.UTF-8", "SHELL=/bin/sh",
           "PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"]
    for asset in ("deb_installer.py", "menu_integration.py", "cutefish-store.py"):
        shutil.copyfile(Path("app/src/main/assets") / asset, private / asset)
    shutil.copyfile("luminux-apt.so", private / "luminux-apt.so")
    shutil.copyfile("tools/apt.sh", private / "apt.sh")

    def worker(script):
        subprocess.run([*runner, "-0", *env, "/bin/sh", "-ec", ". /tmp/apt.sh\ncd /tmp\n" + script],
                       timeout=300, check=True)

    def policy(*args):
        return subprocess.check_output([*runner, "-i", "1000:1000", *env,
            "WAYLAND_DISPLAY=cutefish-0", "XDG_RUNTIME_DIR=/tmp/w", "XDG_CONFIG_HOME=/tmp/config",
            "XDG_CACHE_HOME=/tmp/cache", "/usr/bin/python3", "-I", "/tmp/menu_integration.py", *args],
            timeout=45)

    def locate():
        return [r for r in json.loads(policy("list"))["apps"] if r["id"] == "geany.desktop"]

    def measure(command):
        start = time.monotonic_ns()
        policy(command)
        return round((time.monotonic_ns() - start) / 1e6, 2)

    cold = measure("sync")
    warm = [measure("sync") for _ in range(7)]
    prepare = [measure("prepare") for _ in range(7)]
    inventory = json.loads((private / "cache/luminux/menus.json").read_text())
    print("PRoot ARM64, ms including proot and Python startup", len(inventory["apps"]),
          "launchers, first sync", cold, "warm median", median(warm), "prepare median", median(prepare))
    app, = locate()
    assert app["enabled"] and app["package"] == "geany" and app["version"]
    policy("disable", app["id"])
    assert not locate()[0]["enabled"]
    pref = private / "config/luminux/menu-preferences.json"
    saved = pref.read_bytes()
    worker("store_configure\napt-get download geany\napt-get -o Dpkg::Use-Pty=0 -y remove geany")
    assert not launcher.exists() and not locate()
    assert pref.read_bytes() == saved
    worker("""python3 -I - <<'REVIEW'
import runpy
from pathlib import Path
api = runpy.run_path("/tmp/deb_installer.py")
review, snapshot = api["prepare"](next(Path("/tmp").glob("geany_*_arm64.deb")))
api["publish"](snapshot, review.digest).replace(api["INBOX"])
REVIEW
digest=$(sha256sum /tmp/luminux-local.deb | cut -d' ' -f1)
live_store "install-debfile-$digest"
""")
    current, = locate()
    assert pref.read_bytes() == saved and not current["enabled"]
    assert launcher.read_bytes() == original and current["version"] == app["version"]
    policy("restore")
    assert not json.loads(policy("list"))["automatic"]
    policy("automatic", "on")
    assert locate()[0]["enabled"] and launcher.read_bytes() == original
    print("Verified Geany", app["version"], "removal, local Debian reinstall, opt-out and restore")


if __name__ == "__main__":
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("DESKTOP") != "cutefish-menus":
        raise SystemExit("Requires the prepared disposable Cutefish Actions guest")
    with tempfile.TemporaryDirectory() as stage:
        exercise(Path("/tmp/guest"), Path(stage))
