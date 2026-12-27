// SPDX-License-Identifier: GPL-3.0-or-later
// Used by guest dpkg and its helpers where Android denies hard links.
// Package aliases and rollback files must survive moving from PRoot into
// chroot, where symlinks containing Android host paths would be broken.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

int link(const char *from, const char *to) {
    // Other programs run by maintainer scripts must keep real link
    // semantics, in particular for locks and link count checks.
    const char *name = program_invocation_short_name;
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
