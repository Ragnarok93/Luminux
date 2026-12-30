// SPDX-License-Identifier: GPL-3.0-or-later
// Private live Home mounts. No user paths, file keys or root-side file
// parsing. Only the unprivileged server gets the app's document descriptor.
#include <stddef.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#ifndef FUSE_SUPER_MAGIC
#define FUSE_SUPER_MAGIC 0x65735546
#endif

struct home_port {
    const char *name;
    int fuse, control, gate;
    pid_t server;
};

static void home_close(struct home_port *port) {
    if (!port->name) return;
    if (port->fuse >= 0) close(port->fuse);
    if (port->control >= 0) close(port->control);
    if (port->gate >= 0) close(port->gate);
    port->fuse=port->control=port->gate=-1;
}

// An install is first initialized in .stage-UUID. Only the offline
// migration command may use that form. Match the app, Android user and
// installation ownership before connecting to the single-use socket.
static int home_root(const char *path, int migration, struct stat *st) {
    char user[6]="0";
    int legacy=!strncmp(path,"/data/data/",11);
    const char *rest=path+10;
    if (!legacy) {
        if (strncmp(path,"/data/user/",11)) _exit(125);
        size_t n=strspn(path+11,"0123456789");
        if (!n || n>=sizeof(user) || (n>1 && path[11]=='0')) _exit(125);
        memcpy(user,path+11,n);
        user[n]=0;
        rest=path+11+n;
    }
    const char prefix[]="/app.luminux.android/no_backup/systems/";
    if (strncmp(rest,prefix,sizeof(prefix)-1)) _exit(125);
    const char *folder=rest+sizeof(prefix)-1;
    size_t tag=!strncmp(folder,"linux-",6) ? 6 :
               migration && !strncmp(folder,".stage-",7) ? 7 : 0;
    if (!tag || strlen(folder+tag)!=43 || strcmp(folder+tag+36,"/rootfs")) _exit(125);
    char name[44];
    memcpy(name,folder,tag+36);
    name[tag+36]=0;
    if (!valid_id(name+tag)) _exit(125);
    int base=storage_base(user,legacy);
    int app=directory(base,"app.luminux.android");
    int private=directory(app,"no_backup");
    int systems=directory(private,"systems");
    int instance=directory(systems,name);
    int root=directory(instance,"rootfs");
    struct stat a,b;
    if (fstat(app,&a) || fstat(instance,&b) || fstat(root,st) ||
        a.st_uid!=b.st_uid || a.st_uid!=st->st_uid || a.st_uid%100000<10000 ||
        a.st_uid/100000!=strtoul(user,NULL,10) || st->st_gid!=a.st_uid) _exit(125);
    close(instance);
    close(systems);
    close(private);
    close(app);
    close(base);
    return root;
}

static int home_connect(const char *name, uid_t uid) {
    struct sockaddr_un addr={.sun_family=AF_UNIX};
    int n=snprintf(addr.sun_path+1,sizeof(addr.sun_path)-1,"luminux-%s",name);
    if (n<=0 || (size_t)n>=sizeof(addr.sun_path)-1) _exit(125);
    int socket_fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0);
    if (socket_fd<0 || connect(socket_fd,(struct sockaddr *)&addr,
            offsetof(struct sockaddr_un,sun_path)+1+n)) fail("connect live Home");
    struct ucred peer;
    socklen_t length=sizeof(peer);
    if (getsockopt(socket_fd,SOL_SOCKET,SO_PEERCRED,&peer,&length) ||
        length!=sizeof(peer) || peer.uid!=uid) _exit(125);
    return socket_fd;
}

static int home_wait(pid_t child, int deadline_ms) {
    int status;
    for (;;) {
        pid_t p=waitpid(child,&status,deadline_ms<0 ? 0 : WNOHANG);
        if (p==child) return result(status);
        if (p<0) {
            if (errno==EINTR) continue;
            fail("wait for Home");
        }
        if (!deadline_ms) {
            // An unreaped direct child cannot be replaced by a recycled PID.
            kill(child,SIGKILL);
            while (waitpid(child,NULL,0)<0 && errno==EINTR) {}
            errno=ETIMEDOUT;
            fail("Home timed out");
        }
        usleep(20000);
        deadline_ms=deadline_ms>20 ? deadline_ms-20 : 0;
    }
}

// Create the server before any guest unshare, so it cannot keep that
// namespace mounted. One end of the gate waits for mount(2), then the
// other waits for the server to open and authenticate the selected volume.
// The session variant detaches before the guest becomes a child subreaper.
// The offline migration variant keeps a waitable child for a durable close.
static void home_server(struct home_port *port, const struct stat *st, int migration) {
    char executable[PATH_MAX];
    ssize_t n=readlink("/proc/self/exe",executable,sizeof(executable)-1);
    if (n<=0 || (size_t)n>=sizeof(executable)-1) fail("locate Home server");
    executable[n]=0;
    char *slash=strrchr(executable,'/');
    const char binary[]="libluminux-homefs.so";
    if (!slash || (size_t)(slash+1-executable)+sizeof(binary)>sizeof(executable)) _exit(125);
    memcpy(slash+1,binary,sizeof(binary));

    int gate[2];
    if (signal(SIGCHLD,SIG_DFL)==SIG_ERR ||
        socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,gate)) fail("Home gate");
    port->fuse=open("/dev/fuse",O_RDWR|O_NOFOLLOW|O_CLOEXEC);
    if (port->fuse<0) fail("live Home requires /dev/fuse");
    port->control=home_connect(port->name,st->st_uid);
    port->gate=gate[1];
    port->server=fork();
    if (port->server<0) fail("start Home server");
    if (port->server) {
        close(gate[0]);
        if (!migration && home_wait(port->server,5000)!=0) _exit(125);
        return;
    }
    close(gate[1]);
    if (setsid()<0 || chdir("/")) fail("isolate Home server");
    drop(st);
    if (!migration) {
        pid_t server=fork();
        if (server<0) fail("detach Home server");
        if (server) _exit(0);
    }
    int null=open("/dev/null",O_RDWR|O_CLOEXEC);
    int fuse=fcntl(port->fuse,F_DUPFD_CLOEXEC,6);
    int socket_fd=fcntl(port->control,F_DUPFD_CLOEXEC,6);
    int trigger=fcntl(gate[0],F_DUPFD_CLOEXEC,6);
    if (null<0 || fuse<0 || socket_fd<0 || trigger<0) fail("Home server handles");
    for (int i=0;i<3;i++) if (dup2(null,i)<0) fail("Home server stdio");
    if (dup2(fuse,3)<0 || dup2(socket_fd,4)<0 || dup2(trigger,5)<0) _exit(125);
    DIR *fds=opendir("/proc/self/fd");
    if (!fds) _exit(125);
    for (;;) {
        errno=0;
        struct dirent *entry=readdir(fds);
        if (!entry) {
            if (errno) _exit(125);
            break;
        }
        char *end;
        long fd=strtol(entry->d_name,&end,10);
        if (!*end && fd>5 && fd<=INT_MAX && fd!=dirfd(fds) && close((int)fd)) _exit(125);
    }
    if (closedir(fds)) _exit(125);
    char ready;
    if (read(5,&ready,1)!=1 || ready!='R') _exit(125);
    // Keep fd 5 for the server's readiness byte. Only fd 4 talks to Android.
    char *args[]={executable,migration ? "move" : "session",NULL};
    char *env[]={NULL};
    execve(executable,args,env);
    _exit(125);
}

static void home_empty(int fd,uid_t owner) {
    struct stat st;
    if (fstat(fd,&st) || st.st_uid!=owner) _exit(125);
    DIR *entries=fdopendir(dup(fd));
    if (!entries) fail("list Home mount point");
    errno=0;
    struct dirent *entry;
    while ((entry=readdir(entries))) {
        if (strcmp(entry->d_name,".") && strcmp(entry->d_name,"..")) {
            fputs("Refusing to hide existing files at the Home mount point.\n",stderr);
            _exit(125);
        }
    }
    if (errno || closedir(entries)) fail("verify Home mount point");
}

static void home_send(int control, int dir) {
    char byte='H';
    struct iovec payload={.iov_base=&byte,.iov_len=1};
    union {
        struct cmsghdr align;
        char data[CMSG_SPACE(sizeof(int))];
    } rights={0};
    struct msghdr msg={.msg_iov=&payload,.msg_iovlen=1,
        .msg_control=rights.data,.msg_controllen=sizeof(rights.data)};
    struct cmsghdr *header=CMSG_FIRSTHDR(&msg);
    header->cmsg_level=SOL_SOCKET;
    header->cmsg_type=SCM_RIGHTS;
    header->cmsg_len=CMSG_LEN(sizeof(dir));
    memcpy(CMSG_DATA(header),&dir,sizeof(dir));
    if (sendmsg(control,&msg,MSG_NOSIGNAL)!=1) fail("publish Home");
}

// Normal FUSE access is restricted to the app UID. Do not add allow_other
// for a root-side probe. The first lookup must reach the actual server.
static void home_mount(struct home_port *port, const struct stat *st, int root, int migration) {
    int parent=migration ? AT_FDCWD : directory(root,"home");
    const char *name=migration ? "/mnt" : "luminux";
    int mountpoint=directory(parent,name);
    if (migration) {
        struct stat target;
        if (fstat(mountpoint,&target) || target.st_uid || (target.st_mode&0022)) _exit(125);
    } else home_empty(mountpoint,st->st_uid);
    char target[64],options[180];
    fd_path(mountpoint,target);
    snprintf(options,sizeof(options),
        "fd=%d,rootmode=40700,user_id=%u,group_id=%u,default_permissions",
        port->fuse,(unsigned)st->st_uid,(unsigned)st->st_gid);
    if (mount("luminux-home",target,"fuse",MS_NOSUID|MS_NODEV,options))
        fail("mount live Home");
    close(mountpoint);
    close(port->fuse);
    port->fuse=-1;
    if (send(port->gate,"R",1,MSG_NOSIGNAL)!=1) fail("start live Home");
    // A disconnected or busy document can make NewStore fail before it
    // services any FUSE requests. Wait for both document authentication
    // and FUSE_INIT before probing this new mount.
    struct pollfd gate={.fd=port->gate,.events=POLLIN};
    char ready;
    if (poll(&gate,1,20000)<=0 || recv(port->gate,&ready,1,MSG_DONTWAIT)!=1 || ready!='R') {
        fputs("Home could not be opened. Reconnect the original drive and retry.\n",stderr);
        _exit(125);
    }
    close(port->gate);
    port->gate=-1;
    pid_t child=fork();
    if (child<0) fail("probe live Home");
    if (!child) {
        drop(st);
        int dir=directory(parent,name);
        struct statfs fs;
        struct stat entry;
        if (fstatfs(dir,&fs) || (unsigned long)fs.f_type!=FUSE_SUPER_MAGIC ||
            fstat(dir,&entry) || entry.st_uid!=st->st_uid ||
            fstatat(dir,port->name,&entry,AT_SYMLINK_NOFOLLOW)==0 || errno!=ENOENT)
            _exit(125);
        home_send(port->control,dir);
        _exit(0);
    }
    if (!migration) close(parent);
    if (home_wait(child,30000)!=0) {
        (void)send(port->control,"F",1,MSG_NOSIGNAL);
        fputs("Live Home could not be opened. Check the selected drive.\n",stderr);
        _exit(125);
    }
    if (!migration) home_close(port);
}

// Only the mounting namespace needs privilege. A dropped child waits for
// the app to close its directory handles and request a synchronized release.
static int home_migrate(struct home_port *port, const struct stat *st) {
    if (unshare(CLONE_NEWNS) || mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL))
        fail("private Home namespace");
    home_mount(port,st,-1,1);
    pid_t client=fork();
    if (client<0) fail("wait for Home client");
    if (!client) {
        drop(st);
        char byte;
        ssize_t n;
        do { n=recv(port->control,&byte,1,0); } while (n<0 && errno==EINTR);
        _exit(n==1 && byte=='Q' ? 0 : 125);
    }
    int result=home_wait(client,-1);
    // An abandoned control channel can leave an Android read or write
    // blocked with an open descriptor. Only detach our private mount.
    // Give the server a chance to drain before stopping our direct child.
    // EBUSY on the normal path is also a failure, never acknowledge it.
    if (result!=0 || umount2("/mnt",0)) {
        (void)umount2("/mnt",MNT_DETACH);
        drop(st);
        (void)home_wait(port->server,5000);
        return 125;
    }
    drop(st);
    if (home_wait(port->server,30000)!=0) return 125;
    if (send(port->control,"D",1,MSG_NOSIGNAL)!=1) return 125;
    home_close(port);
    return 0;
}
