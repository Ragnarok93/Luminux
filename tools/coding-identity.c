// SPDX-License-Identifier: GPL-3.0-or-later
// Debian ARM64 guest only. T3 uses the boot UUID together with PID and
// process start time to distinguish provider processes across restarts.
// Private sessions have their own PID namespace and no global /proc/sys.
#define _GNU_SOURCE
// Supply both symbol names even when a build sets _FILE_OFFSET_BITS=64.
#undef _FILE_OFFSET_BITS
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int enabled;

__attribute__((constructor))
static void identify_session(void) {
    const char *pids = getenv("LUMINUX_PIDS");
    if (!pids || strcmp(pids, "private") || !geteuid()) return;
    char exe[PATH_MAX];
    ssize_t length = readlink("/proc/self/exe", exe, sizeof(exe));
    if (length <= 0 || (size_t)length >= sizeof(exe)) return;
    exe[length] = 0;
    const char *name = strrchr(exe, '/');
    if (!name) return;
    ++name;
    const int desktop = !strcmp(name, "t3code");
    enabled = desktop || !strcmp(name, "t3");
    // The packaged desktop starts its own server with the same binary.
    // /usr/bin/env may be the CLI trampoline. Do not propagate the
    // dedicated preload from the server to provider shells or programs.
    if (strcmp(name, "env") && (!desktop || getenv("ELECTRON_RUN_AS_NODE"))) {
        const char *preload = getenv("LD_PRELOAD");
        if (preload && !strcmp(preload, "/tmp/coding-runtime/coding-identity.so")) unsetenv("LD_PRELOAD");
    }
}

static int valid_identity(int fd) {
    struct stat info;
    char id[37];
    if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != geteuid() ||
        info.st_nlink != 1 || info.st_size != sizeof(id) || (info.st_mode & 0022) ||
        pread(fd, id, sizeof(id), 0) != sizeof(id) || id[36] != '\n') return 0;
    for (int i = 0; i < 36; ++i) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (id[i] != '-') return 0;
        } else if (!((id[i] >= '0' && id[i] <= '9') || (id[i] >= 'a' && id[i] <= 'f'))) {
            return 0;
        }
    }
    return 1;
}

// On glibc AArch64 both open and open64 use the same 64-bit openat ABI.
int open(const char *path, int flags, ...) {
    mode_t mode = 0;
    if ((flags & O_CREAT) || (flags & O_TMPFILE) == O_TMPFILE) {
        va_list args;
        va_start(args, flags);
        mode = va_arg(args, mode_t);
        va_end(args);
    }
    int fd = openat(AT_FDCWD, path, flags, mode);
    if (fd >= 0 || !enabled || errno != ENOENT ||
        (flags & ~(O_CLOEXEC | O_NOCTTY | O_NONBLOCK | O_LARGEFILE | O_NOFOLLOW)) ||
        strcmp(path, "/proc/sys/kernel/random/boot_id")) return fd;
    // Never redirect denied reads, writes, O_PATH or any other pathname.
    fd = openat(AT_FDCWD, "/tmp/luminux-session-id", flags | O_NOFOLLOW | O_NONBLOCK);
    if (fd >= 0) {
        if (valid_identity(fd)) return fd;
        close(fd);
    }
    errno = ENOENT;
    return -1;
}

extern __typeof__(open) open64 __attribute__((alias("open")));
