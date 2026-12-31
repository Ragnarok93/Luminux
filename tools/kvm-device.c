// SPDX-License-Identifier: GPL-3.0-or-later
// Debian AArch64 QEMU 10 opens /dev/kvm again to probe its host CPU, even
// with -accel kvm,device=/dev/fdset/1. Keep the device out of the chroot.
// The only capability here is the verified fd already delegated to QEMU.
#define _GNU_SOURCE
#undef _FILE_OFFSET_BITS
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

static int device = -1;

__attribute__((constructor))
static void retain_device(void) {
    const char *value = getenv("LUMINUX_KVM_FD");
    if (!value || !*value || strspn(value, "0123456789") != strlen(value)) return;
    long inherited = strtol(value, NULL, 10);
    // Do not propagate either setting to any executable started later.
    unsetenv("LD_PRELOAD");
    unsetenv("LUMINUX_KVM_FD");
    struct stat exe, qemu, node;
    if (!geteuid() || inherited < 3 || inherited > INT_MAX ||
        stat("/proc/self/exe", &exe) || stat("/usr/bin/qemu-system-aarch64", &qemu) ||
        exe.st_dev != qemu.st_dev || exe.st_ino != qemu.st_ino ||
        fstat(inherited, &node) || !S_ISCHR(node.st_mode) || node.st_rdev != makedev(10, 232) ||
        (fcntl(inherited, F_GETFL) & O_ACCMODE) != O_RDWR ||
        ioctl(inherited, _IO(0xAE, 0), 0) != 12) return;
    // QEMU consumes and closes the original at -add-fd processing time.
    device = fcntl(inherited, F_DUPFD_CLOEXEC, 3);
}

static int scratch_probe(const char *path, int flags) {
    return device >= 3 && flags == (O_RDWR | O_CLOEXEC) && !strcmp(path, "/dev/kvm");
}

// On glibc AArch64 open/open64 share the same 64-bit openat ABI.
int open(const char *path, int flags, ...) {
    if (scratch_probe(path, flags)) return fcntl(device, F_DUPFD_CLOEXEC, 3);
    mode_t mode = 0;
    if ((flags & O_CREAT) || (flags & O_TMPFILE) == O_TMPFILE) {
        va_list args;
        va_start(args, flags);
        mode = va_arg(args, mode_t);
        va_end(args);
    }
    return openat(AT_FDCWD, path, flags, mode);
}

extern __typeof__(open) open64 __attribute__((alias("open")));

// Preserve glibc's missing-mode checks for fortified callers.
extern int __openat_2(int dirfd, const char *path, int flags);
int __open_2(const char *path, int flags) {
    if (scratch_probe(path, flags)) return fcntl(device, F_DUPFD_CLOEXEC, 3);
    return __openat_2(AT_FDCWD, path, flags);
}

extern __typeof__(__open_2) __open64_2 __attribute__((alias("__open_2")));
