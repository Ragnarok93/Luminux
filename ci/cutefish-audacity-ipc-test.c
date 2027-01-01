// SPDX-License-Identifier: GPL-3.0-or-later
// Run as an unprivileged user, installed as /work/audacity in the disposable
// Debian build container. Model the 3.7.3 single-instance call sequence.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sem.h>
#include <sys/shm.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

static void participant(const char *role)
{
    assert(!getenv("LD_PRELOAD"));
    key_t base = ftok("/tmp/w", 0);
    assert(base != -1);
    int segment = shmget(base, sizeof(int), IPC_CREAT | 0600);
    if (!strcmp(role, "linked")) {
        assert(segment == -1);
        return;
    }
    assert(segment >= 0);
    int *port = shmat(segment, NULL, 0);
    assert(port != (void *)-1);
    int server = semget(ftok("/tmp/w", 1), 1, IPC_CREAT | 0600);
    assert(server >= 0);
    key_t latch = ftok("/tmp/w", 2);
    assert(semget(latch, 1, IPC_CREAT | IPC_EXCL | 0600) == -1 && errno == EEXIST);
    int lock = semget(latch, 1, 0);
    assert(lock >= 0);
    struct sembuf op = {0, -1, SEM_UNDO};
    assert(semop(lock, &op, 1) == 0);
    if (!strcmp(role, "interrupted")) return; // The kernel releases the lock.
    op.sem_flg |= IPC_NOWAIT;
    if (!strcmp(role, "client")) {
        assert(semop(server, &op, 1) == -1 && errno == EAGAIN);
        assert(*port == 37123);
    } else {
        assert(semop(server, &op, 1) == 0);
        *port = 37123;
    }
    op.sem_op = 1; // Audacity deliberately retains IPC_NOWAIT | SEM_UNDO.
    assert(semop(lock, &op, 1) == 0);
    if (!strcmp(role, "server")) {
        assert(write(STDOUT_FILENO, "R", 1) == 1);
        pause();
    }
}

static pid_t launch(const char *role, int out)
{
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        alarm(10);
        if (out >= 0) assert(dup2(out, STDOUT_FILENO) >= 0);
        assert(setenv("LD_PRELOAD", "/tmp/luminux-audacity-ipc.so", 1) == 0);
        execl("/proc/self/exe", "/usr/bin/audacity", role, (char *)NULL);
        _exit(127);
    }
    if (out < 0) {
        int status;
        assert(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    }
    return child;
}

int main(int argc, char **argv)
{
    assert(geteuid() != 0);
    if (argc == 2) {
        participant(argv[1]);
        return 0;
    }
    alarm(20);
    assert(mkdir("/tmp/w", 0700) == 0);
    assert(symlink("/tmp/w", "/tmp/w/audacity-ipc") == 0);
    launch("linked", -1);
    assert(unlink("/tmp/w/audacity-ipc") == 0);
    launch("interrupted", -1);
    int ready[2];
    assert(pipe(ready) == 0);
    pid_t owner = launch("server", ready[1]);
    close(ready[1]);
    char token;
    assert(read(ready[0], &token, 1) == 1 && token == 'R');
    close(ready[0]);
    launch("client", -1);
    assert(kill(owner, SIGKILL) == 0);
    int status;
    assert(waitpid(owner, &status, 0) == owner && WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    launch("recover", -1);
    assert(unlink("/tmp/w/audacity-ipc/port") == 0);
    assert(unlink("/tmp/w/audacity-ipc/server") == 0);
    assert(unlink("/tmp/w/audacity-ipc/lock") == 0);
    assert(rmdir("/tmp/w/audacity-ipc") == 0);
    assert(rmdir("/tmp/w") == 0);
    puts("Verified Audacity IPC isolation, second launch, interrupted startup and crash recovery");
    return 0;
}
