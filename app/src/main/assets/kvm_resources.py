# SPDX-License-Identifier: GPL-3.0-or-later
"""Budget a single unprivileged QEMU child inside the KVM worker.

No monitor path, TCP port, or command forwarding. The only control channel
is an anonymous stream inherited by QEMU. Failure to tune must not stop a
running desktop, especially while it is syncing files.
"""
import errno
import fcntl
import json
import os
from pathlib import Path
import select
import socket
import time

MIB = 1024 ** 2
INTERVAL = 4


def memory():
    # Android RAM Plus and SwapFree must not be counted as physical RAM.
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                n, unit = value.split()
                if unit == "kB":
                    values[key] = int(n) // 1024
        if 0 <= values["MemAvailable"] <= values["MemTotal"] and values["MemTotal"]:
            return values["MemTotal"], values["MemAvailable"]
    except (OSError, ValueError, KeyError):
        pass
    return None


def pressure(resource, kind):
    try:
        for line in Path("/proc/pressure", resource).read_text().splitlines():
            if line.startswith(kind + " avg10="):
                return float(line.split()[1][6:])
    except (OSError, ValueError):
        pass
    return None


def space(fd):
    # Measure the backing filesystem of the locked disk, not Home, which
    # may live on unrelated or slow removable media.
    if fd is not None:
        info = os.fstatvfs(fd)
        return info.f_bavail * info.f_frsize // MIB


def capability(fd, number):
    try:
        return fcntl.ioctl(fd, 0xAE03, number)  # KVM_CHECK_EXTENSION
    except OSError:
        return 0


def budget(accelerator):
    try:
        cores = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cores = os.cpu_count() or 2
    recommended = capability(accelerator, 9)  # KVM_CAP_NR_VCPUS
    maximum = capability(accelerator, 66)     # KVM_CAP_MAX_VCPUS
    count = max(1, min(cores, recommended or maximum or 8, maximum or 16, 16))

    # QEMU virt starts RAM at 1 GiB. Keep the original 32-bit map unless
    # KVM advertises sufficient IPA width for a larger RAM range.
    limit = 8192 if capability(accelerator, 165) >= 36 else 3072  # ARM_VM_IPA_SIZE
    host = memory()
    if host is None:
        return count, 1536
    total, available = host
    if available < 1024:
        raise OSError(errno.ENOMEM, "Low available memory")
    ceiling = min(limit, total * 5 // 8, available - max(512, total // 10))
    return count, max(768, ceiling // 128 * 128)


def target(ceiling, current, spare, host, stalls):
    """Guest MiB, changed in bounded steps with separate recovery thresholds."""
    total, available = host
    reserve = max(768, total // 6)
    if available < reserve or stalls:
        # Never request pages the guest needs. Its driver's OOM deflation
        # and free-page reporting continue independently of this loop.
        return max(min(1024, ceiling), current - min(256, max(0, spare - 512)))
    if available > reserve + 512 and spare < 768:
        return min(ceiling, current + 256)
    return current


def write_limit(free, previous):
    # Slow a growing sparse workspace before it crowds out Android. Never
    # resize a live filesystem, throttle reads or touch the shared Home.
    if free < 512:
        return 4 * MIB
    if free < 1024:
        return 16 * MIB
    return previous if free < 1536 else 0


class Governor:
    def __init__(self, cmd, extra, accelerator, state=None):
        self.state = state
        if state is not None and space(state) < 256:
            raise OSError(errno.ENOSPC, "Low workspace storage")
        self.cpus, self.ceiling = budget(accelerator)
        cmd[cmd.index("-smp") + 1] = str(self.cpus)
        cmd[cmd.index("-m") + 1] = f"{self.ceiling}M"
        if self.ceiling > 3072:
            index = cmd.index("-machine") + 1
            cmd[index] = cmd[index].replace("highmem=off",
                "highmem=on,highmem-mmio=off,highmem-ecam=off,highmem-redists=off")
        self.channel, self.child = socket.socketpair()
        self.channel.settimeout(.5)
        self.reader = self.channel.makefile("rb")
        extra.append(self.child.fileno())
        cmd.extend(["-chardev", f"socket,id=budget,fd={self.child.fileno()},server=off",
                    "-mon", "chardev=budget,mode=control",
                    "-device", "virtio-balloon-device,id=ram,deflate-on-oom=on,"
                    f"free-page-reporting=on,guest-stats-polling-interval={INTERVAL}"])
        self.ready = self.disabled = False
        self.last = self.next = self.rate = 0
        self.threads = {}
        self.limited = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.reader.close()
        self.channel.close()
        self.child.close()

    def started(self, pid):
        self.child.close()
        self.pid = pid

    def _reply(self):
        for _ in range(16):  # Async events may precede a command reply.
            line = self.reader.readline(16384)
            if not line.endswith(b"\n"):
                raise ConnectionError()
            reply = json.loads(line)
            if not isinstance(reply, dict):
                raise ValueError()
            if "event" not in reply:
                return reply
        raise ValueError()

    def _command(self, name, **args):
        self.channel.sendall(json.dumps({"execute": name, "arguments": args}).encode() + b"\n")
        return self._reply().get("return")

    def _connect(self):
        if "QMP" not in self._reply() or self._command("qmp_capabilities") != {}:
            raise ValueError()
        self.ready = True
        for cpu in self._command("query-cpus-fast") or ():
            tid = cpu["thread-id"]
            if type(tid) is int and tid > 0 and self._owns(tid):
                try:
                    self.threads[tid] = os.sched_getaffinity(tid)
                except OSError:
                    pass

    def _owns(self, tid):
        return Path(f"/proc/{self.pid}/task/{tid}").is_dir()

    def _cpu(self):
        # vCPUs sleep when idle. Keep the full launch topology and let
        # Android schedule freely except during sustained CPU contention.
        if not self.threads:
            return
        try:
            allowed = os.sched_getaffinity(0)
        except OSError:
            return
        busy = pressure("cpu", "some")
        if busy is None:
            # Some Android kernels hide PSI. Use sustained runnable demand
            # from sysinfo, with a separate recovery threshold.
            try:
                load = os.getloadavg()[0] / max(1, len(allowed))
            except OSError:
                load = 0
            if .8 < load < 1.2:
                return
            restrict = load >= 1.2
        else:
            if 12 < busy < 30:
                return
            restrict = busy >= 30
        restrict = restrict and len(allowed) >= 4
        if not restrict and not self.limited:
            return
        if restrict:
            # Reserve a share of the eligible CPUs without touching any
            # other process, the I/O threads, or the Android cpuset.
            allowed = set(sorted(allowed)[max(1, len(allowed) // 4):])
        for tid, original in self.threads.items():
            mask = allowed & original
            if mask and self._owns(tid):
                try:
                    if os.sched_getaffinity(tid) != mask:
                        os.sched_setaffinity(tid, mask)
                except OSError:
                    pass  # Device policy can forbid per-thread affinity.
        self.limited = restrict

    def _ram(self):
        host = memory()
        if not host or self.ceiling <= 1024:
            return
        report = self._command("qom-get", path="/machine/peripheral/ram", property="guest-stats")
        if not isinstance(report, dict) or report["last-update"] <= self.last:
            return  # Also covers pre-balloon images and a stopped driver.
        self.last = report["last-update"]
        if not isinstance(report["stats"], dict):
            return
        spare = report["stats"].get("stat-available-memory")
        if type(spare) is not int or not 0 <= spare <= self.ceiling * MIB:
            return  # QEMU reports an unsigned -1 for unsupported metrics.
        actual = self._command("query-balloon")
        if not actual:
            return
        current = actual["actual"] // MIB
        if not 1024 <= current <= self.ceiling:
            return
        amount = target(self.ceiling, current, spare // MIB, host, (pressure("memory", "full") or 0) >= 1)
        if amount != current:
            self._command("balloon", value=amount * MIB)

    def _disk(self):
        if self.state is not None:
            rate = write_limit(space(self.state), self.rate)
            if rate != self.rate and self._command("block_set_io_throttle", device="state",
                    bps=0, bps_rd=0, bps_wr=rate, iops=0, iops_rd=0, iops_wr=0) == {}:
                self.rate = rate

    def tick(self):
        now = time.monotonic()
        if self.disabled or now < self.next:
            return
        try:
            if not self.ready:
                if not select.select([self.channel], [], [], 0)[0]:
                    return  # QEMU may still be waiting for the display.
                self._connect()
            self.next = now + INTERVAL
            self._cpu()
            self._disk()
            self._ram()
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            self.disabled = True
