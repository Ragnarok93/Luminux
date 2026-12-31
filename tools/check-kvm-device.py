# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the Debian QEMU scratch-device adapter without any KVM access."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

# The executable models the identity and ioctl responses of a delegated
# device. File descriptions, fcntl, close-on-exec and loader binding are
# real. Block /dev/kvm in the fixture even if the CI machine has KVM.
fixture = r"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <unistd.h>

static int test(const char *name) { return !strcmp(getenv("CASE"), name); }
uid_t geteuid(void) { return test("root") ? 0 : 11001; }

int stat(const char *path, struct stat *st) {
    memset(st, 0, sizeof(*st));
    if (!strcmp(path, "/proc/self/exe")) return 0;
    return strcmp(path, "/usr/bin/qemu-system-aarch64") || test("other");
}

int fstat(int fd, struct stat *st) {
    memset(st, 0, sizeof(*st));
    st->st_mode = test("file") ? S_IFREG : S_IFCHR;
    st->st_rdev = makedev(10, test("node") ? 1 : 232);
    return 0;
}

int ioctl(int fd, unsigned long op, ...) {
    assert(op == _IO(0xAE, 0));
    return test("api") ? 0 : 12;
}

int openat(int dir, const char *path, int flags, ...) {
    if (!strncmp(path, "/dev/kvm", 8)) { errno = ENOENT; return -1; }
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list args;
        va_start(args, flags);
        mode = va_arg(args, mode_t);
        va_end(args);
    }
    return syscall(SYS_openat, dir, path, flags, mode);
}

extern int __open_2(const char *, int);
extern int __open64_2(const char *, int);
int __openat_2(int dir, const char *path, int flags) {
    assert(!(flags & O_CREAT));
    return openat(dir, path, flags);
}

int main(int argc, char **argv) {
    int inherited = atoi(argv[1]);
    assert(close(inherited) == 0);  // QEMU consumes -add-fd before probing.
    int flags = O_RDWR | O_CLOEXEC;
    assert(open("/dev/kvm", O_RDONLY | O_CLOEXEC) < 0);
    assert(open("/dev/kvm", flags | O_NOFOLLOW) < 0);
    assert(__open64_2("/dev/kvm-other", flags) < 0);
    int file = open("ordinary", O_WRONLY | O_CREAT | O_TRUNC, 0600);
    assert(file >= 0);
    assert(__open_2("ordinary", O_RDONLY) >= 0);
    int copies[] = {open("/dev/kvm", flags), open64("/dev/kvm", flags),
                    __open_2("/dev/kvm", flags), __open64_2("/dev/kvm", flags)};
    if (test("valid")) {
        assert(!getenv("LUMINUX_KVM_FD") && !getenv("LD_PRELOAD"));
        for (int i = 0; i < 4; ++i) {
            assert(copies[i] >= 3 && fcntl(copies[i], F_GETFD) == FD_CLOEXEC);
            char byte;
            assert(read(copies[i], &byte, 1) == 1 && byte == 'a'+i);
            close(copies[i]);
        }
    } else {
        for (int i = 0; i < 4; ++i) assert(copies[i] < 0);
    }
}
"""

with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    shim = tmp / "kvm-device.so"
    exe = tmp / "probe"
    cc = ["gcc", "-Wall", "-Werror", "-O2"]
    sp.run([*cc, "-shared", "-fPIC", "-Wl,-z,max-page-size=16384,-z,relro,-z,now",
            Path(__file__).with_name("kvm-device.c"), "-o", shim], check=True)
    sp.run([*cc, "-Wl,--export-dynamic", "-x", "c", "-", "-o", exe], input=fixture.encode(), check=True)
    device = tmp / "test"
    device.write_bytes(b"abcd")
    for variant in ("valid", "root", "file", "other", "node", "api", "readonly", "invalid"):
        with device.open("rb" if variant == "readonly" else "r+b") as handle:
            fd = handle.fileno()
            env = dict(os.environ, LD_PRELOAD=str(shim), CASE=variant,
                       LUMINUX_KVM_FD=str(fd) if variant != "invalid" else "2bad")
            sp.run([exe, str(fd)], env=env, cwd=tmp, pass_fds=[fd], check=True, timeout=5)
    assert (tmp / "ordinary").stat().st_mode & 0o777 == 0o600
    qemu = shutil.which("qemu-system-aarch64")
    if qemu:
        imports = sp.check_output(["readelf", "-Ws", qemu], text=True)
        exports = sp.check_output(["readelf", "-Ws", shim], text=True)
        for symbol in ("open64", "__open64_2"):
            assert f" {symbol}@GLIBC_" in imports and f" {symbol}\n" in exports
print("Verified QEMU's plain and fortified ARM probe opens, fd reuse, isolation and rejection cases")
