// SPDX-License-Identifier: GPL-3.0-or-later
// ARM64 CI only. Check the socket probe's actual credentials, then simulate
// an offline Android policy. No socket may reach the network in this fixture.
#include <errno.h>
#include <linux/capability.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

int __wrap_socket(int family, int type, int protocol) {
    if (family!=AF_INET || protocol!=0 ||
        (type!=(SOCK_DGRAM|SOCK_CLOEXEC) && type!=(SOCK_STREAM|SOCK_CLOEXEC))) _exit(81);
    gid_t group;
    if (getuid()!=11001 || geteuid()!=11001 || getgid()!=11001 || getegid()!=11001 ||
        getgroups(1,&group)!=1 || group!=3003 || prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)!=1) _exit(82);
    struct __user_cap_header_struct header={.version=_LINUX_CAPABILITY_VERSION_3};
    struct __user_cap_data_struct caps[_LINUX_CAPABILITY_U32S_3]={0};
    if (syscall(SYS_capget,&header,caps)) _exit(83);
    for (size_t i=0;i<_LINUX_CAPABILITY_U32S_3;++i) {
        if (caps[i].inheritable || caps[i].permitted || caps[i].effective) _exit(84);
    }
    errno=EACCES;
    return -1;
}
