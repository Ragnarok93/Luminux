// SPDX-License-Identifier: GPL-3.0-or-later
// Used by guest dpkg and its helpers where Android denies hard links.
// Package aliases and rollback files must survive moving from PRoot into
// chroot, where symlinks containing Android host paths would be broken.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

// systemd-hwdb first tries O_TMPFILE, then publishes the completed database
// with linkat(). Android may permit the first step and deny the second.
// Advertise that limitation at creation time so systemd uses its own
// same-directory temporary file, sync and atomic rename instead.
int openat(int dirfd, const char *path, int flags, ...) {
    int temporary = (flags & O_TMPFILE) == O_TMPFILE;
    if (temporary && program_invocation_short_name &&
        !strcmp(program_invocation_short_name, "systemd-hwdb")) {
        errno = EOPNOTSUPP;
        return -1;
    }
    static _Thread_local int (*next_openat)(int, const char *, int, ...);
    if (!next_openat) next_openat = dlsym(RTLD_NEXT, "openat");
    if (!next_openat) { errno = ENOSYS; return -1; }
    if (!temporary && !(flags & O_CREAT)) return next_openat(dirfd, path, flags);
    va_list ap;
    va_start(ap, flags);
    mode_t mode = va_arg(ap, mode_t);
    va_end(ap);
    return next_openat(dirfd, path, flags, mode);
}

// openat and openat64 share the same ARM64 glibc ABI.
extern __typeof__(openat64) openat64 __attribute__((alias("openat")));

// shadow-utils writes its PID to /etc/<database>.<pid>, then links it
// to <database>.lock and immediately stats the PID file to verify ownership.
// Publish the complete file atomically without replacing a competing lock.
// Only the matching, single verification reads the renamed inode as an alias.
static _Thread_local struct {
    char source[64], target[64];
    pid_t pid;
    dev_t device;
    ino_t inode;
} pending;

static int account_lock(const char *from, const char *to) {
    const char *db[] = {"passwd", "shadow", "group", "gshadow", "subuid", "subgid"};
    for (size_t i = 0; i < sizeof db / sizeof db[0]; i++) {
        char source[64], target[64];
        snprintf(target, sizeof target, "/etc/%s.lock", db[i]);
        if (strcmp(to, target)) continue;
        snprintf(source, sizeof source, "/etc/%s.%ld", db[i], (long)getpid());
        if (strcmp(from, source)) break;
        struct stat st;
        if (lstat(from, &st)) return -1;
        if (!S_ISREG(st.st_mode) || st.st_nlink != 1) { errno = EPERM; return -1; }
        if (renameat2(AT_FDCWD, from, AT_FDCWD, to, RENAME_NOREPLACE)) return -1;
        strcpy(pending.source, source);
        strcpy(pending.target, target);
        pending.pid = getpid();
        pending.device = st.st_dev;
        pending.inode = st.st_ino;
        return 0;
    }
    return linkat(AT_FDCWD, from, AT_FDCWD, to, 0);
}

int stat(const char *path, struct stat *st) {
    if (!pending.source[0] || strcmp(path, pending.source))
        return fstatat(AT_FDCWD, path, st, 0);
    pending.source[0] = 0;
    if (pending.pid != getpid() || !fstatat(AT_FDCWD, path, st, AT_SYMLINK_NOFOLLOW))
        return fstatat(AT_FDCWD, path, st, 0);
    if (errno != ENOENT) return -1;
    if (fstatat(AT_FDCWD, pending.target, st, AT_SYMLINK_NOFOLLOW)) return -1;
    if (st->st_dev != pending.device || st->st_ino != pending.inode ||
        !S_ISREG(st->st_mode) || st->st_nlink != 1) { errno = ESTALE; return -1; }
    st->st_nlink = 2;
    return 0;
}

// Both glibc symbol names use the same ABI on the ARM64 guest.
_Static_assert(sizeof(struct stat64) == sizeof(struct stat), "requires 64-bit stat");
int stat64(const char *path, struct stat64 *st) {
    return stat(path, (struct stat *)st);
}

int link(const char *from, const char *to) {
    const char *name = program_invocation_short_name;
    static const char *const account_tools[] = {
        "groupadd", "groupmod", "groupdel", "gpasswd", "useradd", "usermod",
        "userdel", "chfn", "chsh", "chage", "passwd", "chpasswd"
    };
    if (name && !strncmp(to, "/etc/", 5)) {
        for (size_t i = 0; i < sizeof account_tools / sizeof account_tools[0]; i++)
            if (!strcmp(name, account_tools[i])) return account_lock(from, to);
    }
    if (!name || (strcmp(name, "dpkg") && strcmp(name, "dpkg-divert") &&
                  strcmp(name, "dpkg-statoverride")))
        return linkat(AT_FDCWD, from, AT_FDCWD, to, 0);

    int in = open(from, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (in < 0) return -1;
    int out = -1, error = 0;
    struct stat st;
    if (fstat(in, &st)) goto fail;
    if (!S_ISREG(st.st_mode)) { errno = EPERM; goto fail; }
    out = open(to, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (out < 0) goto fail;
    char buf[65536];
    for (;;) {
        ssize_t size = read(in, buf, sizeof buf);
        if (size < 0 && errno == EINTR) continue;
        if (size < 0) goto fail;
        if (!size) break;
        for (ssize_t pos = 0; pos < size;) {
            ssize_t n = write(out, buf + pos, size - pos);
            if (n < 0 && errno == EINTR) continue;
            if (n < 0) goto fail;
            if (!n) { errno = EIO; goto fail; }
            pos += n;
        }
    }
    struct timespec times[] = {st.st_atim, st.st_mtim};
    if (fchmod(out, st.st_mode & 0777) || futimens(out, times)) goto fail;
    close(in);
    if (!close(out)) return 0;
    error = errno;
    unlink(to);
    errno = error;
    return -1;
fail:
    error = errno;
    close(in);
    if (out >= 0) { close(out); unlink(to); }
    errno = error;
    return -1;
}
