// SPDX-License-Identifier: GPL-3.0-or-later
// The root manager starts only this packaged executable. No shell text from users.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

static void fail(const char *step) {
    perror(step);
    _exit(125);
}

#include "desktop.h"

static void drop(const struct stat *st) {
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) fail("no_new_privs");
    if (setgroups(0,NULL) || setresgid(st->st_gid,st->st_gid,st->st_gid) ||
        setresuid(st->st_uid,st->st_uid,st->st_uid) || geteuid()!=st->st_uid) fail("drop privileges");
}

int main(int argc, char **argv) {
    if (argc < 3 || geteuid()!=0) return 125;
    int desktop = !strcmp(argv[1],"desktop");
    const char *render=NULL;
    if (desktop && argc==5) {
        if (strcmp(argv[4],"128")==0) render="renderD128";
        else if (strcmp(argv[4],"129")==0) render="renderD129";
        else if (strcmp(argv[4],"kgsl")==0) render="kgsl-3d0";
        else return 125;
    } else if (argc != (desktop ? 4 : 3)) return 125;
    int probe = !strcmp(argv[1], "probe");
    int shell = !strcmp(argv[1], "shell");
    if (!desktop && !probe && !shell && strcmp(argv[1], "check")) return 125;
    const char *path = argv[2];
    if (strncmp(path, "/data/user/", 11) != 0 && strncmp(path, "/data/data/", 11) != 0) return 125;
    if (!strstr(path, "/app.luminux.android/no_backup/systems/") || strstr(path, "/../")) return 125;
    int temp = -1;
    int fd = desktop ? desktop_root(path,argv[3],&temp) : open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_DIRECTORY);
    if (fd < 0) fail("open rootfs");
    struct stat st;
    if (fstat(fd, &st) || st.st_uid % 100000 < 10000 || st.st_gid != st.st_uid) return 125;
    int shared = 0;
    if (desktop) {
        if (unshare(CLONE_NEWPID)) {
            // Android kernels built without PID namespaces report EINVAL.
            // Never treat a permission denial as missing kernel support.
            if (errno != EINVAL) fail("private PID namespace unavailable");
            shared = 1;
        }
        pid_t child = fork();
        if (child<0) fail("namespace fork");
        if (child) {
            drop(&st);
            int status;
            while (waitpid(child,&status,0)<0) if (errno!=EINTR) fail("namespace wait");
            return result(status);
        }
        private_mounts(fd,temp,render,shared);
    }
    if (fchdir(fd) || chroot(".") || chdir("/")) fail("chroot");
    close(fd);
    drop(&st);
    if (probe) {
        puts("LUMINUX_READY");
        return 0;
    }
    // No inherited root-manager descriptors or environment in the guest.
    long max = sysconf(_SC_OPEN_MAX);
    if (max < 0) return 125;
    for (long i=3; i<max; ++i) close((int)i);
    char *env[] = {"HOME=/home/luminux","PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                   "TERM=xterm-256color","LC_ALL=C.UTF-8","SHELL=/bin/sh","USER=luminux",NULL,NULL};
    if (desktop) {
        env[6] = shared ? "LUMINUX_PIDS=shared" : "LUMINUX_PIDS=private";
        return supervise(env,shared);
    }
    if (shell) {
        if (chdir("/home/luminux") != 0) fail("open guest home");
        char *tty[] = {"/bin/sh","-i",NULL};
        execve(tty[0],tty,env);
        fail("start interactive shell");
    }
    char *args[] = {"/bin/sh","-c","[ -r /etc/os-release ] && printf 'LUMINUX_READY\\n'",NULL};
    execve(args[0],args,env);
    fail("start guest shell");
}
