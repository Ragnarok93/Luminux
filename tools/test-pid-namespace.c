// ARM64 CI only. Keep the real mount namespace and simulate the kernel
// response for just the PID namespace request.
#define _GNU_SOURCE
#include <errno.h>
#include <sched.h>

int __real_unshare(int flags);
int __wrap_unshare(int flags) {
    if (flags != CLONE_NEWPID) return __real_unshare(flags);
    errno = FORCE_PID_ERROR;
    return -1;
}
