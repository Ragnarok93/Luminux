# SPDX-License-Identifier: GPL-3.0-or-later
"""Live upstream smoke test in a disposable ARM64 Debian 13 container."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import traceback

sys.path.insert(0, str(Path("app/src/main/assets").resolve()))
import coding_tools as manager
import coding_t3

assert os.getuid() != 0 and platform.machine() == "aarch64"
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp()
failed = []
for key in manager.TOOLS:
    try:
        print("Checking", key, flush=True)
        manager.operate("install", key, lambda msg: None)
        receipt = manager.state(key)
        binary = manager.ROOT / key / receipt["release"] / receipt["exe"]
        print(key, receipt["version"], binary.name, receipt["size"], "verified", flush=True)
        command = coding_t3.command(key, binary) if key in manager.T3 else [str(binary)]
        for prefix in ([], ["proot", "-r", "/", "-i", "1000:1000"]):
            mode = "PRoot" if prefix else "native"
            result = subprocess.run([*prefix, *command, "--version"], capture_output=True, timeout=50,
                                    cwd=Path.home(), stdin=subprocess.DEVNULL)
            print(key, mode, result.returncode, result.stdout[:180], result.stderr[:360], flush=True)
            if result.returncode:
                failed.append((key, mode))
    except Exception:
        traceback.print_exc()
        failed.append((key, "install or launch"))
assert not failed, failed
