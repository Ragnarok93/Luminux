// SPDX-License-Identifier: GPL-3.0-or-later
// The root manager starts only this packaged executable. No shell text from users.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/capability.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

static void fail(const char *step) {
    perror(step);
    _exit(125);
}

#include "desktop.h"

// The app declares android.permission.INTERNET. A root manager may replace
// its groups entirely, so never copy the root shell's supplementary groups.
// Only the networked Android guest gets the corresponding AID_INET group.
static void drop_identity(const struct stat *st, int network, int storage) {
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) fail("no_new_privs");
    int has_inet=0;
#ifdef __ANDROID__
    // Restore the app user's AID_EVERYBODY only for the opted-in FUSE
    // share. No media_rw, sdcard_rw or root-manager groups are inherited.
    const gid_t groups[]={3003,(st->st_uid/100000)*100000+9997};
    if (network) {
        has_inet=setgroups(storage ? 2 : 1,groups)==0;
        if (!has_inet && storage) has_inet=setgroups(1,groups)==0;
        if (!has_inet) perror("Android Internet group unavailable");
    }
#endif
    if ((!has_inet && setgroups(0,NULL)) || setresgid(st->st_gid,st->st_gid,st->st_gid) ||
        setresuid(st->st_uid,st->st_uid,st->st_uid) || geteuid()!=st->st_uid) fail("drop privileges");
    if (network) {
        // Most kernels clear capabilities on uid change. Also handle root
        // managers with inheritable capabilities or non-default securebits.
        struct __user_cap_header_struct header={.version=_LINUX_CAPABILITY_VERSION_3};
        struct __user_cap_data_struct caps[_LINUX_CAPABILITY_U32S_3]={0};
        if (syscall(SYS_capget,&header,caps)) fail("check guest capabilities");
        for (size_t i=0;i<_LINUX_CAPABILITY_U32S_3;++i) {
            if (!(caps[i].inheritable || caps[i].permitted || caps[i].effective)) continue;
            memset(caps,0,sizeof(caps));
            if (syscall(SYS_capset,&header,caps)) fail("drop guest capabilities");
            break;
        }
    }
}

static void drop(const struct stat *st) {
    drop_identity(st,0,0);
}

// No connections, DNS lookups or packets. A denied socket should be visible
// independently of resolver errors and must not prevent offline desktop use.
static void check_socket(int type, const char *name) {
    int fd=socket(AF_INET,type|SOCK_CLOEXEC,0);
    if (fd<0) perror(name);
    else close(fd);
}

#include "home-mount.h"

// Ctrl-C, Ctrl-\ and Ctrl-Z can reach the supervisor along with the
// foreground job. A caught handler resets on exec, unlike SIG_IGN.
static void shell_tty_signal(int sig) { (void)sig; }

// Called only after chroot, privilege drop and descriptor cleanup. A shell
// can leave background jobs writing to Home, even in a different process
// group. Adopt those jobs and wait for them without opening host /proc.
static int interactive_shell(char **env) {
    if (chdir("/home/luminux") != 0) fail("open guest home");
    if (prctl(PR_SET_CHILD_SUBREAPER,1,0,0,0)) fail("shell child supervisor");
    if (signal(SIGCHLD,SIG_DFL)==SIG_ERR || signal(SIGINT,shell_tty_signal)==SIG_ERR ||
        signal(SIGQUIT,shell_tty_signal)==SIG_ERR || signal(SIGTSTP,shell_tty_signal)==SIG_ERR)
        fail("shell signal handling");
    pid_t shell=fork();
    if (shell<0) fail("shell fork");
    if (!shell) {
        char *tty[] = {"/bin/sh","-i",NULL};
        execve(tty[0],tty,env);
        fail("start interactive shell");
    }
    int code=125, flags=0;
    for (;;) {
        int status;
        pid_t pid=waitpid(-1,&status,flags);
        if (pid<0) {
            if (errno==EINTR) continue;
            if (errno==ECHILD) return code;
            fail("shell wait");
        }
        if (pid==shell) {
            code=result(status);
            flags=WNOHANG;
        } else if (pid==0) {
            fputs("Waiting for background jobs to finish before closing Home.\n",stderr);
            flags=0;
        }
    }
}

// An opt-in launch prepares a disposable mount/PID tree. Until the
// unprivileged probe succeeds no Linux executable has run. EOF before
// commitment therefore permits exactly one ordinary, read-only proc launch
// using the original pinned descriptors. Never retry a started desktop.
static int try_browser_root(const char *path, const char *id, int *root, int *temp,
                            const struct stat *st, struct home_port *port) {
    int notify[2];
    if (access("/proc/self/ns/user",F_OK) || access("/proc/self/ns/pid",F_OK) ||
        access("/proc/self/ns/net",F_OK) || pipe2(notify,O_CLOEXEC)) return -1;
    pid_t candidate=fork();
    if (candidate==0) {
        close(notify[0]);
        int next_temp=-1;
        int next_root=desktop_root(path,id,&next_temp);
        if (!same_directory(next_root,*root) || !same_directory(next_temp,*temp)) _exit(125);
        *root=browser_root_mount(next_root);
        *temp=next_temp;
        return notify[1];
    }
    close(notify[1]);
    if (candidate<0) { close(notify[0]); return -1; }
    char ready;
    ssize_t n;
    do { n=read(notify[0],&ready,1); } while (n<0 && errno==EINTR);
    close(notify[0]);
    if (n<0) fail("read browser namespace probe");
    if (n>0) { home_close(port); drop(st); }
    int status;
    while (waitpid(candidate,&status,0)<0) if (errno!=EINTR) fail("browser namespace wait");
    if (n>0) _exit(result(status));
    return -1;
}

// A browser probe may fall back to the regular desktop namespace. Test
// pivot and credentials in a throwaway copy first, before committing the
// single-use Home descriptor. Only the chosen branch can mount Home.
static void home_browser_probe(int root, int notify, const struct stat *st) {
    pid_t probe=fork();
    if (probe<0) fail("Home browser probe");
    if (!probe) {
        if (unshare(CLONE_NEWNS) || mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL))
            fail("private browser probe namespace");
        int copy=directory(AT_FDCWD,"/mnt");
        if (!same_directory(root,copy)) _exit(125);
        enter_browser_root(copy);
        close_browser_fds(-1);
        drop_identity(st,1,0);
        _exit(browser_namespace_probe() ? 0 : 125);
    }
    if (home_wait(probe,10000)!=0 || write(notify,"Y",1)!=1) _exit(125);
    close(notify);
}

int main(int argc, char **argv) {
    if (argc < 3 || geteuid()!=0) return 125;
    int requested = !strcmp(argv[1],"desktop-browser");
    int desktop = requested || !strcmp(argv[1],"desktop");
    int system_vm = !strcmp(argv[1],"kvm-system");
    int kvm = !strcmp(argv[1],"kvm") || system_vm;
    int accelerator=-1;
    int apt = !strcmp(argv[1],"apt");
    int migration=!strcmp(argv[1],"home");
    int shell=!strcmp(argv[1],"shell");
    struct home_port port={0};
    if ((desktop || shell || migration) && argc>3 && !strncmp(argv[argc-1],"home-",5)) {
        port.name=argv[--argc];
        if (!valid_id(port.name+5)) return 125;
    }
    if (migration && !port.name) return 125;
    int share=requested && argc>4 && !strcmp(argv[argc-1],"android-files");
    if (share) --argc;
    // Never permit a host directory or mount descriptor to become guest
    // standard input/output, including when the caller closed a stream.
    if (requested || kvm || apt || port.name) for (int i=0;i<3;++i) {
        struct stat stream;
        if (fstat(i,&stream) || S_ISDIR(stream.st_mode)) return 125;
    }
    const char *render=NULL;
    if ((desktop || kvm) && argc==5) {
        if (strcmp(argv[4],"128")==0) render="renderD128";
        else if (strcmp(argv[4],"129")==0) render="renderD129";
        else if (desktop && strcmp(argv[4],"kgsl")==0) render="kgsl-3d0";
        else return 125;
    } else if (argc != (desktop || kvm || apt ? 4 : 3)) return 125;
    int probe = !strcmp(argv[1], "probe");
    if (!desktop && !kvm && !apt && !probe && !shell && !migration && strcmp(argv[1], "check")) return 125;
    const char *path = argv[2];
    if (strncmp(path, "/data/user/", 11) != 0 && strncmp(path, "/data/data/", 11) != 0) return 125;
    if (!strstr(path, "/app.luminux.android/no_backup/systems/") || strstr(path, "/../")) return 125;
    int temp=-1, pinned=-1;
    struct stat st;
    if (port.name) {
        pinned=home_root(path,migration,&st);
        home_server(&port,&st,migration);
        if (migration) return home_migrate(&port,&st);
        if (shell && (unshare(CLONE_NEWNS) || mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL)))
            fail("private terminal namespace");
    }
    int pinned_shell=port.name!=NULL;
#ifdef __ANDROID__
    // Verify the Android package owner for a networked terminal too.
    pinned_shell |= shell;
#endif
    int fd=apt ? root_with_stage(path,argv[3],&temp,1) :
        (desktop || kvm) ? desktop_root(path,argv[3],&temp) :
        pinned_shell ? home_root(path,0,&st) : open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_DIRECTORY);
    if (fd<0) fail("open rootfs");
    if (port.name) {
        if (!same_directory(pinned,fd)) return 125;
        close(pinned);
    }
    if (fstat(fd, &st) || st.st_uid % 100000 < 10000 || st.st_gid != st.st_uid) return 125;
    int shared = 0, notify = -1, bound = 0;
    if (desktop) {
        if (requested) {
            notify=try_browser_root(path,argv[3],&fd,&temp,&st,&port);
            if (notify<0) fputs("Browser namespaces unavailable. Keeping standard chroot.\n",stderr);
        }
        if (unshare(CLONE_NEWPID)) {
            // Android kernels built without PID namespaces report EINVAL.
            // Never treat a permission denial as missing kernel support.
            if (notify>=0 || errno != EINVAL) fail("private PID namespace unavailable");
            shared = 1;
        }
        pid_t child = fork();
        if (child<0) fail("namespace fork");
        if (child) {
            if (notify>=0) close(notify);
            home_close(&port);
            drop(&st);
            int status;
            while (waitpid(child,&status,0)<0) if (errno!=EINTR) fail("namespace wait");
            return result(status);
        }
        private_mounts(fd,temp,render,shared,notify>=0,0,requested);
        if (share) {
            // try_browser_root can enter a second private mount namespace.
            // A bind source pinned in the original namespace is invalid there.
            int phone=android_storage(st.st_uid);
            if (phone<0) perror("Android emulated storage unavailable to the chroot helper");
            else {
                bound=android_bind(fd,phone,st.st_uid);
                close(phone);
                if (!bound) fputs("Could not attach Android files at the private desktop mount point.\n",stderr);
            }
        }
    } else if (apt) {
        // APT index and download operations have their own lease, private
        // scratch, read-only procfs and no access to Home or render nodes.
        private_mounts(fd,temp,NULL,1,0,1,0);
    } else if (kvm) {
        // The approved worker gets one capability, never a root process,
        // changed device permissions or a device node in the desktop.
        accelerator=open("/dev/kvm",O_RDWR|O_NOFOLLOW|O_CLOEXEC);
        struct stat device;
        if (accelerator<3 || fstat(accelerator,&device) || !S_ISCHR(device.st_mode) ||
            device.st_rdev!=((10u<<8)|232u) || ioctl(accelerator,_IO(0xAE,0),0)!=12) return 124;
        private_mounts(fd,temp,render,1,0,1,0);
    }
    int browser=notify>=0;
    if (port.name) {
        if (browser) {
            home_browser_probe(fd,notify,&st);
            notify=-1;
        }
        home_mount(&port,&st,fd,0);
    }
    if (browser) enter_browser_root(fd);
    else if (fchdir(fd) || chroot(".") || chdir("/")) fail("chroot");
    close(fd);
    if (browser || kvm || apt) close_browser_fds(kvm ? accelerator : notify);
    int network=desktop || shell || apt;
    drop_identity(&st,network,bound);
    if (network) {
        check_socket(SOCK_DGRAM,"Native chroot IPv4 UDP socket");
        check_socket(SOCK_STREAM,"Native chroot IPv4 TCP socket");
    }
    if (probe) {
        puts("LUMINUX_READY");
        return 0;
    }
    // No inherited root-manager descriptors or environment in the guest.
    if (!browser && !kvm && !apt) {
        long max = sysconf(_SC_OPEN_MAX);
        if (max < 0) return 125;
        for (long i=3; i<max; ++i) close((int)i);
    }
    char *env[] = {"HOME=/home/luminux","PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                   "TERM=xterm-256color","LC_ALL=C.UTF-8","SHELL=/bin/sh","USER=luminux",NULL,NULL,NULL,NULL};
    if (apt) {
        if (!getuid() || !geteuid() || prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)!=1) return 125;
        env[0]="HOME=/tmp";
        char *args[]={"/bin/sh","-ec",". /tmp/apt-prepare.sh",NULL};
        return supervise(env,1,args);
    }
    if (kvm) {
        // Test the inherited file description again as the final worker.
        // QEMU's -add-fd + kvm,device=/dev/fdset/1 needs no reopen.
        if (ioctl(accelerator,_IO(0xAE,0),0)!=12 ||
            fcntl(accelerator,F_SETFD,0)) return 124;
        char inherited[48];
        snprintf(inherited,sizeof(inherited),"LUMINUX_KVM_FD=%d",accelerator);
        env[6]=inherited;
        env[7]=system_vm ? (render ? "LUMINUX_VM=render" : "LUMINUX_VM=system") :
                            "LUMINUX_VM=browser";
        if (chdir("/tmp")) fail("worker directory");
        env[0]="HOME=/tmp";
        char *args[]={"/usr/bin/python3","-I","/tmp/kvm_session.py","--worker",NULL};
        return supervise(env,1,args);
    }
    if (desktop) {
        env[6] = shared ? "LUMINUX_PIDS=shared" : "LUMINUX_PIDS=private";
        if (browser) {
            if (notify>=0) {
                if (!browser_namespace_probe() || write(notify,"Y",1)!=1) return 125;
                close(notify);
            }
            env[7]="LUMINUX_BROWSER_NS=ready";
            fputs("Native chroot: browser namespace probe passed, process-only procfs\n",stderr);
        } else if (requested) {
            env[7]="LUMINUX_BROWSER_NS=unavailable";
        }
        if (bound) env[8]="LUMINUX_ANDROID_BOUND=1";
        char *args[]={"/bin/sh","/tmp/desktop.sh",NULL};
        return supervise(env,shared,args);
    }
    if (shell) return interactive_shell(env);
    char *args[] = {"/bin/sh","-c","[ -r /etc/os-release ] && printf 'LUMINUX_READY\\n'",NULL};
    execve(args[0],args,env);
    fail("start guest shell");
}
