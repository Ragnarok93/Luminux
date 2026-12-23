// SPDX-License-Identifier: GPL-3.0-or-later
// Private mounts exist only in the disposable desktop namespace.
#include <sched.h>
#include <signal.h>
#include <sys/mount.h>
#include <sys/wait.h>
#include <limits.h>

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
static int desktop_root(const char *path, const char *id, int *temp) {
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
    snprintf(folder, sizeof(folder), "display-%s", id);
    *temp = directory(directory(app, "files"), folder);
    struct stat a, b, c;
    if (fstat(app,&a) || fstat(root,&b) || fstat(*temp,&c) ||
        a.st_uid / 100000 != strtoul(user, NULL, 10) ||
        a.st_uid != b.st_uid || a.st_uid != c.st_uid || (c.st_mode & 0077)) _exit(125);
    return root;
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

static void private_mounts(int root, int temp, const char *render) {
    char target[64], source[64];
    fd_path(temp, source);
    fd_path(directory(root,"tmp"),target);
    if (mount(source,target,NULL,MS_BIND,NULL)) fail("session directory");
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
    if (mount("proc",target,"proc",MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL))
        fail("private proc");
    fd_path(directory(root,"dev"),target);
    if (mount("tmpfs",target,"tmpfs",MS_NOSUID|MS_NOEXEC,"mode=0755,size=1m"))
        fail("private dev");
    int dev = directory(root,"dev");
    struct stat st;
    if (fstat(dev,&st) || st.st_uid != 0 || (st.st_mode & 0022) || fchdir(dev)) _exit(125);
    // Create nodes only on the new, root-owned tmpfs. Never bind the host /dev tree.
    if (render) render_device(render);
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

// Android holds a POSIX write lock for the session lifetime. Stop and app
// death both release it, even if the root manager proxies the terminal.
static int active(int fd) {
    struct flock l = {.l_type=F_WRLCK, .l_whence=SEEK_SET, .l_start=0, .l_len=1};
    return fcntl(fd,F_GETLK,&l)==0 && l.l_type==F_WRLCK;
}

static int result(int status) {
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128+WTERMSIG(status);
}

// The supervisor is PID 1, already running under the Android application UID.
// Exiting it causes the kernel to reap all remaining processes in this namespace.
static int supervise(char **env) {
    int lease = open("/tmp/lease",O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (lease<0 || !active(lease)) {
        fputs("No active Luminux session\n",stderr);
        return 125;
    }
    pid_t desktop = fork();
    if (desktop < 0) fail("desktop fork");
    if (!desktop) {
        char *args[] = {"/bin/sh","/tmp/desktop.sh",NULL};
        execve(args[0],args,env);
        fail("start desktop");
    }
    while (active(lease)) {
        int status;
        pid_t pid;
        while ((pid=waitpid(-1,&status,WNOHANG))>0) {
            if (pid==desktop) return result(status);
        }
        if (pid<0 && errno!=EINTR) fail("desktop wait");
        usleep(200000);
    }
    return 0;
}
