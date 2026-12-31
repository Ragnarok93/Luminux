#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# The system guest sudo rule names this one file. Do not source any shell
# profiles or accept command, environment, package options or paths from Home.
set -eu
cd /
umask 022
exec /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C \
    DEBIAN_FRONTEND=noninteractive SYSTEMD_PAGER=cat /usr/bin/python3 -I - "${SUDO_UID:-}" "$@" <<'PY'
import fcntl
from contextlib import closing
import grp
import http.client
import json
import os
from pathlib import Path
import pwd
import re
import socket
import subprocess
import sys

PACKAGES = {
    "flatpak": ("flatpak", "bubblewrap", "fuse3", "xdg-desktop-portal", "xdg-desktop-portal-gtk"),
    "snap": ("snapd", "apparmor", "squashfs-tools"),
    "docker": ("docker.io", "docker-cli", "iptables"),
    "podman": ("podman", "uidmap", "fuse-overlayfs", "netavark", "passt", "slirp4netns"),
}
APT = ("apt-get", "-o", "Dir::Etc::SourceList=/etc/apt/sources.list.d/debian.sources",
       "-o", "Dir::Etc::SourceParts=-", "-o", "Acquire::Retries=2",
       "-o", "Acquire::https::Timeout=60", "-o", "Acquire::AllowInsecureRepositories=false",
       "-o", "APT::Get::AllowUnauthenticated=false", "-o", "Dpkg::Options::=--force-confold")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate(args):
    if args in (["update"], ["fex", "setup"]):
        return
    if len(args) == 2 and args[0] == "setup" and args[1] in PACKAGES:
        return
    if len(args) == 3 and args[1] in ("install", "remove"):
        name = args[2]
        if args[0] == "snap" and len(name) <= 40 and re.search("[a-z]", name) and \
                re.fullmatch("[a-z0-9]+(-[a-z0-9]+)*", name):
            return
        if args[0] == "fex" and re.fullmatch(r"[a-z0-9][a-z0-9.+-]{0,126}[a-z0-9.](?::amd64)?", name):
            return
    raise ValueError("Choose one supported component or a single valid package name.")


def guest_uid(caller):
    require(os.geteuid() == 0 and os.uname().machine == "aarch64"
            and Path("/run/systemd/system").is_dir()
            and Path("/var/lib/luminux/provisioned-v1").is_file(),
            "Open the Luminux system guest first.")
    account = pwd.getpwnam("luminux")
    uid = account.pw_uid
    flags = Path("/proc/cmdline").read_text().split()
    require(10000 <= uid < 10**9 and uid == account.pw_gid and str(uid) == caller
            and "luminux.system=1" in flags and f"luminux.uid={uid}" in flags,
            "Use the Luminux desktop account in the system guest.")
    return uid


def run(*args, uid=None, read=False):
    # Drop credentials before starting any desktop program. Never let a
    # root process read a per-user container, portal or Flatpak config.
    identity = {}
    if uid is not None:
        runtime = f"/run/user/{uid}"
        env = dict(PATH=os.environ["PATH"], LC_ALL="C.UTF-8", HOME="/home/luminux",
                   USER="luminux", LOGNAME="luminux", DISPLAY=":1", XDG_RUNTIME_DIR=runtime,
                   DBUS_SESSION_BUS_ADDRESS=f"unix:path={runtime}/bus")
        for key in ("data", "config", "cache", "state"):
            env[f"XDG_{key.upper()}_HOME"] = f"/var/lib/luminux/{key}"
        identity = dict(user=uid, group=uid, extra_groups=os.getgrouplist("luminux", uid), env=env)
    result = subprocess.run(args, check=True, text=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE if read else None, **identity)
    if read:
        return result.stdout.strip()


def apt(packages=None):
    run(*APT, "--error-on=any", "update")
    operation = ["--with-new-pkgs", "upgrade"] if packages is None else ["install", *packages]
    run(*APT, "-y", "--no-remove", "--no-install-recommends", *operation)
    run(*APT, "check")


def flatpak(uid):
    run("bwrap", "--ro-bind", "/", "/", "--unshare-user", "--unshare-pid", "--unshare-net",
        "--proc", "/proc", "--dev", "/dev", "--die-with-parent", "/usr/bin/true", uid=uid)
    run("dbus-update-activation-environment", "--systemd", "DISPLAY", "XDG_DATA_HOME",
        "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", uid=uid)
    run("systemctl", "--user", "daemon-reload", uid=uid)
    for unit in ("xdg-desktop-portal-gtk.service", "xdg-desktop-portal.service"):
        run("systemctl", "--user", "start", unit, uid=uid)
        run("systemctl", "--user", "is-active", unit, uid=uid)
    run("flatpak", "--user", "list", "--app", uid=uid)
    print("Flatpak user sandbox and desktop portals verified.")


class Snapd(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(60)
        self.sock.connect("/run/snapd.socket")


def snapd(path):
    with closing(Snapd("localhost")) as client:
        client.request("GET", "/v2/" + path)
        response = client.getresponse()
        require(response.status == 200, "The guest snapd service could not verify this request.")
        data = json.loads(response.read(4 * 1024**2))
        require(data["type"] == "sync", "Unexpected snapd response.")
        return data["result"]


def snap_ready():
    run("systemctl", "is-active", "snapd.socket")
    require(snapd("system-info").get("confinement") == "strict",
            "Strict Snap confinement is unavailable in this guest. Check AppArmor and restart the guest.")
    run("systemctl", "is-active", "snapd.service")


def strict_app(item, name):
    return (item.get("name") == name and item.get("type") == "app"
            and item.get("confinement") == "strict" and not item.get("devmode")
            and not item.get("jailmode") and not item.get("dangerous"))


def snap_action(operation, name):
    # Names have already passed the exact argv and ASCII checks in validate().
    snap_ready()
    def installed():
        return [entry for entry in snapd("snaps?select=all") if entry["name"] == name]
    if operation == "install":
        matches = snapd("find?name=" + name)
        require(len(matches) == 1 and strict_app(matches[0], name),
                "Choose an application published with strict Snap confinement.")
        run("snap", "install", "--stable", name)
        snap_ready()
        require(any(i.get("status") == "active" and strict_app(i, name) for i in installed()),
                "The installed Snap could not be verified as active and strictly confined.")
    else:
        entries = installed()
        require(entries and all(strict_app(i, name) for i in entries),
                "Choose an installed, strictly confined application.")
        run("snap", "remove", name)
        require(not installed(), "The guest still lists this Snap as installed.")


def docker(uid):
    run("systemctl", "enable", "--now", "docker.service")
    run("systemctl", "is-active", "docker.service")
    run("docker", "info", "--format", "{{.ServerVersion}}")
    # The UI warns that this grants root-equivalent control of the guest.
    group = grp.getgrnam("docker").gr_gid
    if group not in os.getgrouplist("luminux", uid):
        run("usermod", "--append", "--groups", "docker", "luminux")
    require(group in os.getgrouplist("luminux", uid), "Docker group membership failed.")
    run("docker", "--host", "unix:///run/docker.sock", "info", "--format", "{{.ServerVersion}}", uid=uid)
    print("Docker daemon verified. Restart the guest to apply the docker group to this desktop.")


def free_range(lines, ids, uid):
    # useradd may already have provisioned subordinate IDs. Never replace
    # an existing range or map any real account, including Android multiuser IDs.
    occupied = [(n, n+1) for n in ids]
    mine = []
    for line in lines:
        if not line or line.startswith("#"):
            continue
        owner, start, count = line.split(":")
        interval = int(start), int(start) + int(count)
        require(0 < interval[0] < interval[1] < 2**32, "Invalid subordinate ID range.")
        (mine if owner in ("luminux", str(uid)) else occupied).append(interval)
    if mine:
        require(sum(b-a for a,b in mine) >= 65536 and
                all(b <= c or d <= a for a,b in mine for c,d in occupied),
                "An existing subordinate ID allocation needs review. Its mappings were preserved.")
        return None
    start = 100000
    for low, high in sorted(occupied):
        if low >= start + 65536:
            break
        start = max(start, high)
    require(start + 65536 <= 600100000, "No free subordinate ID range is available.")
    return f"{start}-{start+65535}"


def podman(uid):
    options = []
    for kind, ids in (("uid", [entry.pw_uid for entry in pwd.getpwall()]),
                      ("gid", [entry.gr_gid for entry in grp.getgrall()])):
        path = Path("/etc/sub" + kind)
        if not path.exists():
            path.touch(mode=0o644, exist_ok=False)
        interval = free_range(path.read_text().splitlines(), ids, uid)
        if interval:
            options.extend(["--add-sub" + kind + "s", interval])
    if options:
        run("usermod", *options, "luminux")
    # Podman is daemonless. Probe the desktop user's actual rootless
    # namespace and storage rather than starting a privileged API socket.
    info = json.loads(run("podman", "info", "--format", "json", read=True, uid=uid))
    require(info["host"]["security"]["rootless"] is True, "Podman is not running rootless.")
    for kind in ("uid", "gid"):
        rows = run("podman", "unshare", "cat", f"/proc/self/{kind}_map", uid=uid, read=True)
        maps = [tuple(map(int, line.split())) for line in rows.splitlines()]
        require(maps and maps[0] == (0, uid, 1) and sum(row[2] for row in maps[1:]) >= 65536,
                "Podman could not activate the subordinate IDs. Restart the guest and try setup again.")
    print("Rootless Podman and user namespace mappings verified.")


def dispatch(args, uid):
    if args[0] == "fex":
        run("/usr/local/sbin/kvm-fex", *args[1:])
    elif args[0] == "snap":
        snap_action(*args[1:])
    elif args[0] == "update":
        apt()
    else:
        target = args[1]
        apt(PACKAGES[target])
        if target == "snap":
            run("systemctl", "enable", "--now", "apparmor.service", "snapd.socket")
            run("systemctl", "start", "snapd.apparmor.service", "snapd.service")
            run("timeout", "120", "snap", "wait", "system", "seed.loaded")
            snap_ready()
            print("Snap service and strict confinement verified.")
        else:
            {"docker": docker, "podman": podman, "flatpak": flatpak}[target](uid)


if __name__ == "__main__":
    try:
        validate(sys.argv[2:])
        uid = guest_uid(sys.argv[1])
        with open("/run/luminux-services.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            dispatch(sys.argv[2:], uid)
    except (OSError, ValueError, KeyError, TypeError, IndexError, http.client.HTTPException,
            subprocess.CalledProcessError) as exc:
        sys.exit(f"Luminux guest service failed. {exc}")
PY
