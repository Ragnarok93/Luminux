// SPDX-License-Identifier: GPL-3.0-or-later
// Private mounts exist only in the disposable desktop namespace.
#include <sched.h>
#include <poll.h>
#include <signal.h>
#include <sys/mount.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <sys/statvfs.h>
#include <linux/magic.h>
#include <sys/wait.h>
#include <limits.h>
#include <dirent.h>

static int directory(int parent, const char *name) {
    int fd = openat(parent, name, O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
    if (fd == -1) fail(name);
    return fd;
}

static int valid_id(const char *id) {
    if (strlen(id) != 36) return 0;
    for (int i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (id[i] != '-') return 0;
        } else if (!strchr("0123456789abcdef", id[i])) return 0;
    }
    return 1;
}

// Android can expose primary-user storage as a directory, bind mount or
// /data/user/0 -> /data/data. Open the known destination ourselves. Never
// pass a link's contents to openat, or follow a link inside app storage.
static int storage_base(const char *user, int legacy) {
    int data = directory(AT_FDCWD, "/data");
    if (legacy) return directory(data, "data");
    int users = directory(data, "user");
    if (strcmp(user, "0")) return directory(users, user);

    int fd = openat(users, "0", O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
    if (fd >= 0) return fd;
    if (errno != ENOTDIR && errno != ELOOP) fail("open Android user storage");
    char target[64];
    ssize_t count = readlinkat(users, "0", target, sizeof(target)-1);
    if (count < 0) fail("read Android user storage alias");
    target[count] = 0;
    if (strcmp(target, "/data/data") && strcmp(target, "/data/data/") &&
        strcmp(target, "../data") && strcmp(target, "../data/")) {
        fputs("Unsupported Android user storage alias\n", stderr);
        _exit(125);
    }
    return directory(data, "data");
}

// Open each directory relative to a pinned parent, without following guest links.
static int root_with_stage(const char *path, const char *id, int *temp, int apt) {
    // Mount targets must be opened inside the new mount namespace.
    if (unshare(CLONE_NEWNS) || mount(NULL, "/", NULL, MS_REC|MS_PRIVATE, NULL))
        fail("private mount namespace unavailable");
    const char *suffix = "/app.luminux.android/no_backup/systems/linux-";
    if (!valid_id(id)) _exit(125);
    int legacy = !strncmp(path, "/data/data/", 11);
    char user[6] = "0";
    const char *rest = path + 10;
    if (!legacy) {
        if (strncmp(path, "/data/user/", 11)) _exit(125);
        const char *start = path + 11;
        size_t digits = strspn(start, "0123456789");
        if (!digits || digits >= sizeof(user) || (digits > 1 && *start == '0')) _exit(125);
        memcpy(user, start, digits);
        user[digits] = 0;
        rest = start + digits;
    }
    if (strncmp(rest, suffix, strlen(suffix))) _exit(125);
    const char *tag = rest + strlen(suffix);
    if (strlen(tag) != 43 || strcmp(tag+36, "/rootfs")) _exit(125);
    char uuid[37], folder[64];
    memcpy(uuid, tag, 36);
    uuid[36] = 0;
    if (!valid_id(uuid)) _exit(125);
    int app = directory(storage_base(user, legacy), "app.luminux.android");
    int systems = directory(directory(app, "no_backup"), "systems");
    snprintf(folder, sizeof(folder), "linux-%s", uuid);
    int root = directory(directory(systems, folder), "rootfs");
    snprintf(folder, sizeof(folder), "%s-%s", apt ? "apt" : "display", id);
    *temp = directory(directory(app, apt ? "cache" : "files"), folder);
    struct stat a, b, c;
    if (fstat(app,&a) || fstat(root,&b) || fstat(*temp,&c) ||
        a.st_uid / 100000 != strtoul(user, NULL, 10) ||
        a.st_uid != b.st_uid || a.st_uid != c.st_uid || (c.st_mode & 0077)) _exit(125);
    return root;
}

static int desktop_root(const char *path, const char *id, int *temp) {
    return root_with_stage(path,id,temp,0);
}

static void fd_path(int fd, char buf[64]) {
    snprintf(buf,64,"/proc/self/fd/%d",fd);
}

// Only an explicitly selected DRM render node or KGSL device. Preserve existing permissions.
// Missing driver support or a denied bind leaves the software desktop available.
static void render_device(const char *name) {
    char path[64], source[64];
    int kgsl = !strcmp(name,"kgsl-3d0");
    const char *prefix = kgsl ? "" : "dri/";
    snprintf(path,sizeof(path),"/dev/%s%s",prefix,name);
    int fd=open(path,O_PATH|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return;
    struct stat st;
    if (fstat(fd,&st) || !S_ISCHR(st.st_mode) || (!kgsl && mkdir("dri",0755))) { close(fd); return; }
    fd_path(fd,source);
    snprintf(path,sizeof(path),"%s%s",prefix,name);
    int target=open(path,O_CREAT|O_EXCL|O_CLOEXEC|O_WRONLY,0600);
    if (target>=0) {
        if (mount(source,path,NULL,MS_BIND,NULL)) perror("GPU unavailable");
        close(target);
    }
    close(fd);
}

// Optional counters only, on the new root-owned /dev tmpfs before any
// guest runs. Never expose a sysfs tree, permissions change or control.
static void monitor_counter(const char *path, const char *name) {
    int fd=open(path,O_PATH|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return;
    struct stat st;
    struct statfs fs;
    if (!fstat(fd,&st) && S_ISREG(st.st_mode) && (st.st_uid==0 || st.st_uid==1000) &&
        !fstatfs(fd,&fs) && fs.f_type==SYSFS_MAGIC) {
        char source[64];
        fd_path(fd,source);
        int target=open(name,O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC,0000);
        if (target>=0) {
            close(target);
            if (!mount(source,name,NULL,MS_BIND,NULL)) {
                if (!mount(NULL,name,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY|MS_NOEXEC|MS_NOSUID|MS_NODEV,NULL)) {
                    close(fd);
                    return;
                }
                if (umount2(name,MNT_DETACH)) fail("isolate monitor counter");
            }
            unlink(name);
        }
    }
    close(fd);
}

static int same_directory(int a, int b) {
    struct stat x,y;
    return !fstat(a,&x) && !fstat(b,&y) && S_ISDIR(x.st_mode) &&
           x.st_dev==y.st_dev && x.st_ino==y.st_ino;
}

// Pin the Android-user-specific public view before pivoting the browser
// namespace. No path is supplied by Linux or passed through the root shell.
// Never fall back to /data/media, another user's storage or a removable drive.
static int android_storage(uid_t uid) {
    char user[16];
    snprintf(user,sizeof(user),"%u",(unsigned)(uid/100000));
    int flags=O_PATH|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC;
    int storage=open("/storage",flags);
    if (storage<0) return -1;
    int emulated=openat(storage,"emulated",flags);
    close(storage);
    if (emulated<0) return -1;
    int fd=openat(emulated,user,flags);
    close(emulated);
#ifdef __ANDROID__
    // MediaProvider enforces scoped storage access on this FUSE mount.
    struct statfs fs;
    if (fd>=0 && (fstatfs(fd,&fs) || fs.f_type!=0x65735546 /* FUSE_SUPER_MAGIC */)) {
        close(fd);
        errno=ENODEV;
        return -1;
    }
#endif
    return fd;
}

// An optional non-recursive bind in the disposable desktop namespace.
// Pin both ends and remount the new mount, not its underlying directory.
static int android_bind(int root, int phone, uid_t uid) {
    int mnt=openat(root,"mnt",O_PATH|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (mnt<0) return 0;
    int target=openat(mnt,"Android",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    int ready=0;
    if (target<0 || fstat(target,&st) || st.st_uid!=uid) goto done;
    DIR *dir=fdopendir(target);
    if (!dir) goto done;
    struct dirent *entry;
    errno=0;
    while ((entry=readdir(dir))) {
        if (strcmp(entry->d_name,".") && strcmp(entry->d_name,"..")) break;
    }
    if (!entry && !errno) {
        char from[64], to[64];
        fd_path(phone,from);
        fd_path(target,to);
        if (!mount(from,to,NULL,MS_BIND,NULL)) {
            int attached=openat(mnt,"Android",O_PATH|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
            if (attached<0 || !same_directory(attached,phone)) fail("verify Android mount");
            fd_path(attached,to);
            unsigned long flags=MS_BIND|MS_REMOUNT|MS_NOSUID|MS_NODEV|MS_NOEXEC;
            if (!mount(NULL,to,NULL,flags,NULL)) ready=1;
            else {
                perror("restrict Android mount");
                if (umount2(to,MNT_DETACH)) fail("detach Android mount");
            }
            close(attached);
        } else perror("bind Android storage");
    }
    closedir(dir);
    target=-1;
done:
    if (target>=0) close(target);
    close(mnt);
    return ready;
}

// Only inside a second MS_PRIVATE namespace. Give the pinned installation
// its own mount for pivot_root. A non-recursive bind deliberately excludes
// all host submounts. No scratch directories are created in Android or Linux.
static int browser_root_mount(int root) {
    char target[64], source[64];
    int stage=directory(AT_FDCWD,"/mnt");
    struct stat st;
    if (fstat(stage,&st) || st.st_uid || (st.st_mode&0022)) _exit(125);
    fd_path(stage,target);
    fd_path(root,source);
    if (mount(source,target,NULL,MS_BIND,NULL)) fail("private browser root mount");
    int mounted=directory(AT_FDCWD,"/mnt");
    if (!same_directory(root,mounted)) _exit(125);
    return mounted;
}

static void private_mounts(int root, int temp, const char *render, int shared, int browser, int hide_home, int monitor) {
    char target[64], source[64];
    fd_path(temp, source);
    fd_path(directory(root,"tmp"),target);
    if (mount(source,target,NULL,MS_BIND,NULL)) fail("session directory");
    if (hide_home) {
        fd_path(directory(root,"home"),target);
        if (mount("tmpfs",target,"tmpfs",MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,
                  "mode=0000,size=1m")) fail("hide desktop Home");
    }
    // Present an app-prepared account file only in the private mount namespace.
    int etc=directory(root,"etc");
    int original=openat(etc,"passwd",O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    int account=openat(temp,"passwd",O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    struct stat a,b;
    if (original<0 || account<0 || fstat(original,&a) || fstat(account,&b) ||
        !S_ISREG(a.st_mode) || !S_ISREG(b.st_mode) || b.st_nlink!=1 || b.st_size>1048576)
        fail("session account");
    fd_path(account,source);
    fd_path(original,target);
    if (mount(source,target,NULL,MS_BIND,NULL)) fail("session account bind");
    fd_path(directory(root,"proc"),target);
    const unsigned long restricted = MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC;
    if (shared) {
        // Retain Android's procfs visibility policy. Change only the new
        // bind mount in this disposable mount namespace.
        if (mount("/proc",target,NULL,MS_BIND,NULL)) fail("session proc bind");
        // The old descriptor still refers to the covered directory.
        fd_path(directory(root,"proc"),target);
        if (mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|restricted,NULL))
            fail("read-only session proc");
    } else if (browser) {
        // Chromium writes UID and GID maps for its own child processes.
        // Expose ONLY tasks in this new PID namespace. In particular no
        // host sysctls, hardware controls or global procfs data are mounted.
        if (getpid()!=1 || mount("proc",target,"proc",MS_NOSUID|MS_NODEV|MS_NOEXEC,"subset=pid"))
            fail("private process-only procfs");
        int proc=directory(root,"proc");
        struct stat st;
        struct statfs fs;
        struct statvfs flags;
        if (fstatfs(proc,&fs) || fs.f_type!=PROC_SUPER_MAGIC ||
            fstatvfs(proc,&flags) || (flags.f_flag&ST_RDONLY) ||
            fstatat(proc,"sys",&st,AT_SYMLINK_NOFOLLOW)==0 || errno!=ENOENT ||
            fstatat(proc,"cpuinfo",&st,AT_SYMLINK_NOFOLLOW)==0 || errno!=ENOENT ||
            fstatat(proc,"self/uid_map",&st,AT_SYMLINK_NOFOLLOW) ||
            fstatat(proc,"self/gid_map",&st,AT_SYMLINK_NOFOLLOW) ||
            fstatat(proc,"self/setgroups",&st,AT_SYMLINK_NOFOLLOW)) _exit(125);
    } else if (mount("proc",target,"proc",restricted,NULL)) {
        fail("private proc");
    }
    fd_path(directory(root,"dev"),target);
    if (mount("tmpfs",target,"tmpfs",MS_NOSUID|MS_NOEXEC,"mode=0755,size=1m"))
        fail("private dev");
    int dev = directory(root,"dev");
    struct stat st;
    if (fstat(dev,&st) || st.st_uid != 0 || (st.st_mode & 0022) || fchdir(dev)) _exit(125);
    // Create nodes only on the new, root-owned tmpfs. Never bind the host /dev tree.
    if (render) render_device(render);
    if (monitor) {
        monitor_counter("/sys/kernel/gpu/gpu_busy","luminux-gpu-busy");
        monitor_counter("/sys/kernel/gpu/gpu_clock","luminux-gpu-khz");
        monitor_counter("/sys/kernel/gpu/gpu_tmu","luminux-gpu-tmu");
        monitor_counter("/sys/class/kgsl/kgsl-3d0/gpu_busy_percentage","luminux-kgsl-busy");
        monitor_counter("/sys/class/kgsl/kgsl-3d0/gpuclk","luminux-kgsl-hz");
    }
    const char *nodes[] = {"null","zero","random","urandom"};
    for (size_t i=0; i<sizeof(nodes)/sizeof(*nodes); i++) {
        snprintf(source,sizeof(source),"/dev/%s",nodes[i]);
        int f = open(nodes[i],O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
        if (f<0 || mount(source,nodes[i],NULL,MS_BIND,NULL)) fail("device bind");
        close(f);
    }
    if (mkdir("pts",0755) || mount("devpts","pts","devpts",MS_NOSUID|MS_NOEXEC,
        "newinstance,ptmxmode=0666,mode=0620") || symlink("pts/ptmx","ptmx") ||
        mkdir("shm",0755) || mount("tmpfs","shm","tmpfs",MS_NOSUID|MS_NODEV|MS_NOEXEC,
        "mode=1777,size=64m")) fail("private terminals");
}

// The current root must be the mount namespace root for Linux to permit
// unprivileged user namespaces. The old tree never survives as a guest path.
static void enter_browser_root(int root) {
    if (fchdir(root) || syscall(SYS_pivot_root,".",".") || umount2(".",MNT_DETACH) ||
        chdir("/") || !same_directory(root,directory(AT_FDCWD,"/")))
        fail("private browser root transition");
}

// Close even inherited descriptors above a reduced RLIMIT_NOFILE. This
// process is single-threaded, using the PID-only or read-only proc mount.
static void close_browser_fds(int notify) {
    DIR *fds=opendir("/proc/self/fd");
    if (!fds) fail("list browser supervisor descriptors");
    for (;;) {
        errno=0;
        struct dirent *entry=readdir(fds);
        if (!entry) {
            if (errno) fail("read browser supervisor descriptors");
            break;
        }
        char *end;
        long n=strtol(entry->d_name,&end,10);
        if (*end || n<=2 || n>INT_MAX || n==dirfd(fds) || n==notify) continue;
        if (close((int)n)) fail("close browser supervisor descriptor");
    }
    if (closedir(fds)) fail("close browser supervisor directory");
}

static int write_map(const char *path, const char *value) {
    int fd=open(path,O_WRONLY|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return 0;
    ssize_t len=(ssize_t)strlen(value);
    ssize_t written=write(fd,value,len);
    int error=written<0 ? errno : EIO;
    close(fd);
    if (written!=len) { errno=error; return 0; }
    return 1;
}

// Test only the capabilities needed by the namespace sandbox, with the
// exact desktop credentials. Never exec guest code inside the probe.
static int browser_namespace_probe(void) {
    pid_t pid=fork();
    if (pid<0) return 0;
    if (!pid) {
        uid_t uid=getuid();
        gid_t gid=getgid();
        char u[64],g[64];
        snprintf(u,sizeof(u),"%u %u 1\n",(unsigned)uid,(unsigned)uid);
        snprintf(g,sizeof(g),"%u %u 1\n",(unsigned)gid,(unsigned)gid);
        if (!uid || !gid || prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)!=1) _exit(1);
        int dumpable=prctl(PR_GET_DUMPABLE,0,0,0,0);
        if (dumpable<0) _exit(1);
        if (unshare(CLONE_NEWUSER|CLONE_NEWPID|CLONE_NEWNET))
            fail("browser user, PID and network namespaces");
        // Dropping UID before exec may leave the probe's map files owned
        // by root. Never make it dumpable to work around that. Chromium
        // performs its own writes after exec and must still pass its checks.
        if (dumpable!=1) _exit(0);
        if (!write_map("/proc/self/setgroups","deny") ||
            !write_map("/proc/self/uid_map",u) || !write_map("/proc/self/gid_map",g))
            fail("browser UID/GID maps");
        if (geteuid()!=uid || getegid()!=gid) _exit(1);
        _exit(0);
    }
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return 0;
    return WIFEXITED(status) && WEXITSTATUS(status)==0;
}

// Android holds a POSIX write lock for the session lifetime. Stop and app
// death both release it, even if the root manager proxies the terminal.
static int active(int fd) {
    struct flock l = {.l_type=F_WRLCK, .l_whence=SEEK_SET, .l_start=0, .l_len=1};
    return fcntl(fd,F_GETLK,&l)==0 && l.l_type==F_WRLCK;
}

static int result(int status) {
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128+WTERMSIG(status);
}

static volatile sig_atomic_t stopping;
static void request_stop(int sig) { (void)sig; stopping = 1; }

// A subreaper adopts orphaned descendants, including programs that called
// setsid(). Never signal a process group or assume a shared UID means ownership.
// Some phone kernels omit /proc/thread-self/children. Directory entries are
// only candidates; waitpid must confirm each is our own live child.
static int drain_children(DIR *proc) {
    for (int pass=0; pass<120; ++pass) {
        pid_t r;
        do { r=waitpid(-1,NULL,WNOHANG); } while (r>0 || (r<0 && errno==EINTR));
        if (r<0) return errno==ECHILD ? 0 : -1;
        rewinddir(proc);
        struct dirent *entry;
        while ((entry=readdir(proc)) != NULL) {
            char *end;
            long id = strtol(entry->d_name,&end,10);
            if (*end || id<=1 || id>INT_MAX) continue;
            // SIGCHLD is at its default disposition. This single-threaded
            // supervisor cannot recycle a child's PID until it reaps it.
            if (waitpid((pid_t)id,NULL,WNOHANG)==0)
                kill((pid_t)id,pass<15 ? SIGTERM : SIGKILL);
        }
        usleep(50000);
    }
    errno=ETIMEDOUT;
    return -1;
}

// Some su providers merge stdout/stderr and stop draining after a small
// capture limit. Keep that pipe out of the compositor's event loop. Relay
// on the unprivileged supervisor's existing lease/child check, with no
// queue or files. Only discard output when the recipient cannot accept it.
static int merged_log_pipe(void) {
    struct stat a,b;
    return !fstat(1,&a) && !fstat(2,&b) && S_ISFIFO(a.st_mode) &&
           a.st_dev==b.st_dev && a.st_ino==b.st_ino;
}

static void relay_log(int *input, int wait_ms) {
    struct pollfd p={.fd=*input,.events=POLLIN};
    if (poll(&p,1,wait_ms)<=0) return;
    char data[PIPE_BUF];
    ssize_t n=read(*input,data,sizeof(data));
    if (n>0) {
        // The output is nonblocking, and this record fits in one atomic
        // pipe write. Neither a stalled log reader nor EOF can stop Linux.
        ssize_t sent=write(STDOUT_FILENO,data,(size_t)n);
        (void)sent;
    } else if (!n || errno!=EINTR) {
        close(*input);
        *input=-1;
    }
}

static int supervise(char **env, int shared, char **args) {
    int lease = open("/tmp/lease",O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (lease<0 || !active(lease)) {
        fputs("No active Luminux session\n",stderr);
        return 125;
    }
    DIR *proc=NULL;
    if (shared) {
        if (prctl(PR_SET_CHILD_SUBREAPER,1,0,0,0)) fail("session child supervisor");
        proc=opendir("/proc");
        if (!proc) fail("read session process directory");
        if (signal(SIGCHLD,SIG_DFL)==SIG_ERR || signal(SIGHUP,request_stop)==SIG_ERR ||
            signal(SIGTERM,request_stop)==SIG_ERR || signal(SIGINT,request_stop)==SIG_ERR ||
            signal(SIGQUIT,request_stop)==SIG_ERR) fail("session signal handling");
        fputs("Native chroot: shared Android process IDs, private mounts\n",stderr);
    } else {
        fputs("Native chroot: private process IDs and mounts\n",stderr);
    }
    int logs[2]={-1,-1}, old_flags=-1;
    if (!strcmp(args[1],"/tmp/desktop.sh") && merged_log_pipe()) {
        old_flags=fcntl(1,F_GETFL);
        if (old_flags>=0 && !pipe2(logs,O_CLOEXEC) &&
            fcntl(1,F_SETFL,old_flags|O_NONBLOCK)<0) {
            close(logs[0]); close(logs[1]);
            logs[0]=logs[1]=-1;
        }
    }
    int relay=logs[0]>=0;
    pid_t desktop = fork();
    if (desktop < 0) fail("desktop fork");
    if (!desktop) {
        if (relay) {
            close(logs[0]);
            if (dup2(logs[1],1)<0 || dup2(logs[1],2)<0) fail("desktop logging");
            close(logs[1]);
        }
        execve(args[0],args,env);
        fail("start supervised child");
    }
    if (relay) {
        close(logs[1]);
        if (signal(SIGPIPE,SIG_IGN)==SIG_ERR) fail("desktop log signal");
    }
    int code=0;
    while (!stopping && active(lease)) {
        int status;
        pid_t pid;
        while ((pid=waitpid(-1,&status,WNOHANG))>0) {
            if (pid==desktop) {
                code=result(status);
                goto finished;
            }
        }
        if (pid<0 && errno!=EINTR) {
            perror("desktop wait");
            code=125;
            break;
        }
        if (logs[0]>=0) relay_log(&logs[0],200);
        else usleep(200000);
    }
finished:
    if (logs[0]>=0) {
        // A background client may still hold the pipe. Bound final draining.
        for (int i=0;i<16 && logs[0]>=0;++i) relay_log(&logs[0],0);
        if (logs[0]>=0) close(logs[0]);
    }
    // In a private PID namespace this supervisor is PID 1. Exiting it
    // releases the process tree in the kernel. Shared mode must reap it.
    if (shared) {
        if (drain_children(proc)) fail("session cleanup");
        closedir(proc);
        if (!relay) fputs("Native chroot: all session children reaped\n",stderr);
    }
    if (relay) (void)fcntl(1,F_SETFL,old_flags);
    return code;
}
