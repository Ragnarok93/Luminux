// SPDX-License-Identifier: GPL-3.0-or-later
// Audacity 3.7.3, src/AudacityApp.cpp, CreateSingleInstanceChecker().
// Android kernels can omit SysV IPC completely. Preserve Audacity's existing
// socket protocol and its one-server guarantee in the private desktop runtime.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/sem.h>
#include <sys/shm.h>
#include <sys/stat.h>
#include <unistd.h>

enum { PORT = 0x41554400, SERVER, LOCK };
static int enabled, server = -1, lock = -1;
static uint32_t profile;
static void *port;

__attribute__((constructor))
static void identify(void)
{
    const char *preload = getenv("LD_PRELOAD");
    if (!preload || strcmp(preload, "/tmp/luminux-audacity-ipc.so")) return;
    unsetenv("LD_PRELOAD"); // Never propagate this adapter to plugin processes.
    if (!geteuid() || getuid() != geteuid() ||
        strcmp(program_invocation_name, "/usr/bin/audacity")) return;
    char path[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", path, sizeof(path));
    if (n <= 0 || (size_t)n >= sizeof(path)) return;
    path[n] = 0;
    const char *tail = strrchr(path, '/');
    enabled = tail && !strcmp(tail, "/audacity");
}

// Only the main program requests the single-instance objects. Leave any
// unrelated operations, in particular plugin requests, to glibc.
static int from_editor(void *pc)
{
    Dl_info caller;
    return enabled && dladdr(pc, &caller) && caller.dli_fname &&
           !strcmp(caller.dli_fname, program_invocation_name);
}

static int private_fd(int fd, mode_t type)
{
    struct stat st;
    if (fd < 0) return -1;
    if (!fstat(fd, &st) && (st.st_mode & S_IFMT) == type && st.st_uid == geteuid() &&
        !(st.st_mode & 0077) && (type == S_IFDIR || st.st_nlink == 1))
        return fd;
    close(fd);
    errno = EACCES;
    return -1;
}

static int open_channel(void)
{
    const int flags = O_NOFOLLOW | O_CLOEXEC;
    int runtime = private_fd(open("/tmp/w", O_DIRECTORY | flags), S_IFDIR);
    if (runtime < 0) return -1;
    int dir = -1, data = -1, result = -1;
    if (mkdirat(runtime, "audacity-ipc", 0700) && errno != EEXIST) goto out;
    dir = private_fd(openat(runtime, "audacity-ipc", O_DIRECTORY | flags), S_IFDIR);
    if (dir < 0) goto out;
    const int create = O_RDWR | O_CREAT | O_NONBLOCK | flags;
    server = private_fd(openat(dir, "server", create, 0600), S_IFREG);
    if (server < 0) goto out;
    lock = private_fd(openat(dir, "lock", create, 0600), S_IFREG);
    if (lock < 0) goto out;
    data = private_fd(openat(dir, "port", create, 0600), S_IFREG);
    if (data < 0) goto out;
    struct stat st;
    if (fstat(data, &st)) goto out;
    if (st.st_size != 0 && st.st_size != (off_t)sizeof(int)) {
        errno = EINVAL;
        goto out;
    }
    if (!st.st_size && ftruncate(data, sizeof(int))) goto out;
    // Map now, since Audacity checks shmget but dereferences shmat unchecked.
    void *mapping = mmap(NULL, sizeof(int), PROT_READ | PROT_WRITE, MAP_SHARED, data, 0);
    if (mapping == MAP_FAILED) goto out;
    port = mapping;
    result = PORT;
out:
    {
        int saved = errno;
        if (data >= 0) close(data);
        if (dir >= 0) close(dir);
        close(runtime);
        if (result < 0) {
            if (lock >= 0) close(lock);
            if (server >= 0) close(server);
            lock = server = -1;
        }
        errno = saved;
    }
    return result;
}

int shmget(key_t key, size_t size, int flags)
{
    if (size != sizeof(int) || flags != (IPC_CREAT | 0600) ||
        !from_editor(__builtin_return_address(0))) {
        __typeof__(shmget) *next = dlsym(RTLD_NEXT, "shmget");
        return next(key, size, flags);
    }
    // glibc ftok(DataDir, 0), ftok(DataDir, 1), ftok(DataDir, 2).
    if (((uint32_t)key >> 24) || port) {
        errno = EINVAL;
        return -1;
    }
    profile = (uint32_t)key;
    return open_channel();
}

void *shmat(int id, const void *address, int flags)
{
    if (port && id == PORT && from_editor(__builtin_return_address(0))) {
        if (!address && !flags) return port;
        errno = EINVAL;
        return (void *)-1;
    }
    __typeof__(shmat) *next = dlsym(RTLD_NEXT, "shmat");
    return next(id, address, flags);
}

int semget(key_t key, int count, int flags)
{
    if (port && count == 1 && from_editor(__builtin_return_address(0))) {
        if ((uint32_t)key == (profile | (1u << 24)) && flags == (IPC_CREAT | 0600))
            return SERVER;
        if ((uint32_t)key == (profile | (2u << 24))) {
            // Both lock files already exist. Always use the upstream path
            // for an initialized pair, including concurrent first launches.
            if (flags == (IPC_CREAT | IPC_EXCL | 0600)) {
                errno = EEXIST;
                return -1;
            }
            if (!flags) return LOCK;
        }
    }
    __typeof__(semget) *next = dlsym(RTLD_NEXT, "semget");
    return next(key, count, flags);
}

int semop(int id, struct sembuf *ops, size_t count)
{
    if (!port || (id != SERVER && id != LOCK) || !from_editor(__builtin_return_address(0))) {
        __typeof__(semop) *next = dlsym(RTLD_NEXT, "semop");
        return next(id, ops, count);
    }
    // LOCK serializes port publication. SERVER remains locked until process
    // exit, even after a crash. No PID files or stale-lock cleanup required.
    if (count == 1 && ops->sem_num == 0) {
        if (id == LOCK && ops->sem_op == -1 && ops->sem_flg == SEM_UNDO)
            return flock(lock, LOCK_EX);
        // The editor reuses the server operation, including its flags.
        if (id == LOCK && ops->sem_op == 1 && ops->sem_flg == (SEM_UNDO | IPC_NOWAIT))
            return flock(lock, LOCK_UN);
        if (id == SERVER && ops->sem_op == -1 && ops->sem_flg == (SEM_UNDO | IPC_NOWAIT))
            return flock(server, LOCK_EX | LOCK_NB);
    }
    errno = EINVAL;
    return -1;
}
