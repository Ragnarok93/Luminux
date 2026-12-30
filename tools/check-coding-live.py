# SPDX-License-Identifier: GPL-3.0-or-later
"""Live upstream smoke test in a disposable ARM64 Debian 13 container."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import traceback
import tarfile
import itertools
import runpy

sys.path.insert(0, str(Path("app/src/main/assets").resolve()))
import coding_tools as manager
import coding_t3

assert os.getuid() != 0 and platform.machine() == "aarch64"
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp()
failed = []
extract = coding_t3.extract

def trace_layout(app, archive, dest, info):
    if app == "t3-web":
        with tarfile.open(archive, "r|gz") as tar:
            print("T3 CLI files", [x.name for x in itertools.islice(tar, 15)])
    return extract(app, archive, dest, info)

coding_t3.extract = trace_layout
subprocess.run(["/src/proot/src/proot", "-r", "/", "-i", "1000:1000", "/bin/true"], check=True)

for key in manager.TOOLS:
    try:
        print("Checking", key, flush=True)
        manager.operate("install", key, lambda msg: None)
        receipt = manager.state(key)
        binary = manager.ROOT / key / receipt["release"] / receipt["exe"]
        print(key, receipt["version"], binary.name, receipt["size"], "verified", flush=True)
        command = coding_t3.command(key, binary) if key in manager.T3 else [str(binary)]
        for prefix in ([], ["/src/proot/src/proot", "-r", "/", "-i", "1000:1000"]):
            mode = "PRoot" if prefix else "native"
            result = subprocess.run([*prefix, *command, "--version"], capture_output=True, timeout=50,
                                    cwd=Path.home(), stdin=subprocess.DEVNULL)
            print(key, mode, result.returncode, result.stdout[:180], result.stderr[:360], flush=True)
            if result.returncode:
                failed.append((key, mode))
        if key in manager.T3:
            runpy.run_path("tools/check-coding-t3.py")["live_pair"](command)
    except Exception:
        traceback.print_exc()
        failed.append((key, "install or launch"))
assert not failed, failed
