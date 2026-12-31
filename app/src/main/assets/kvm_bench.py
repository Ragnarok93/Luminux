#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run identical bounded workloads as the desktop account on both sides."""
import json
import os
from pathlib import Path
import statistics
import tempfile
import time
import zlib


def measure():
    if not os.getuid():
        raise PermissionError()
    block = bytes(range(251)) * 4096
    def lap(function):
        times = []
        for i in range(4):
            start = time.monotonic_ns()
            function()
            if i:
                times.append((time.monotonic_ns() - start) // 1000)
        return statistics.median(times)
    def cpu():
        for _ in range(16):
            zlib.compress(block, 6)
    def files(folder):
        with tempfile.TemporaryDirectory(dir=folder, prefix=".luminux-bench-") as tmp:
            paths = [Path(tmp) / str(n) for n in range(64)]
            for p in paths:
                p.write_bytes(block[:4096])
            for p in paths:
                p.stat()
                p.read_bytes()
                p.unlink()
    return [lap(cpu), lap(lambda: files(Path.home())), lap(lambda: files("/tmp"))]


def report(native, guest, elapsed):
    for values in (native, guest):
        if not isinstance(values, list) or len(values) != 3 or not all(
                type(t) is int and 0 < t < 180_000_000 for t in values):
            raise ValueError()
    rows = [f"Workspace ready in {elapsed:.1f} s", "", "Median time · Cutefish → VM"]
    for title, left, right in zip(("Compression", "64 files in Home", "64 temporary files"), native, guest):
        rows.append(f"{title}   {left/1000:.1f} → {right/1000:.1f} ms   ({100*(right/left-1):+.0f}%)")
    rows.extend(("", "Higher times are slower. Home uses the same storage. /tmp uses separate filesystems.",
                 "First boot includes installation. Repeat after a restart to compare startup."))
    return "\n".join(rows)


if __name__ == "__main__":
    print(json.dumps(measure()))
