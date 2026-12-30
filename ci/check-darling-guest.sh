#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# One disposable ARM64 Actions runner per guest. Never use a user's rootfs.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $(uname -m) == aarch64 && $EUID != 0 ]]
case "$GUEST_MODE" in
    chroot|proot|proot-user) ;;
    *) echo "Expected GUEST_MODE=chroot or proot" >&2; exit 64 ;;
esac
work=$(mktemp -d /tmp/darwin.XXXXXXXX)
guest="$work/no_backup/systems/linux-$(cat /proc/sys/kernel/random/uuid)/rootfs"
session="$work/session"
mkdir -p -m 700 "$guest" "$session" "$work/setup"

# Match the pinned Termux PRoot and loader used by desktops.yml.
(
    cd "$work"
    curl -fsSL --retry 3 https://github.com/termux/proot/archive/2977dee280e8f58643c53b3eb3d93fdf98a668e8.tar.gz -o proot.tar.gz
    echo 'd6c52a2301069ff40546ed061f55d5a8c5a434aeb92e8a11e695a2464572abc0  proot.tar.gz' | sha256sum -c -
    mkdir proot
    tar xzf proot.tar.gz --strip-components=1 -C proot
    mkdir -p proot/src/linux
    curl -fsSL --retry 6 https://raw.githubusercontent.com/aosp-mirror/platform_bionic/731631f300090436d7f5df80d50b6275c8c60a93/libc/kernel/uapi/linux/ashmem.h -o proot/src/linux/ashmem.h
    sed -i '1i#include <string.h>' proot/src/extension/ashmem_memfd/ashmem_memfd.c
    make -C proot/src -j2 CC=clang LD="clang -fuse-ld=lld" \
        CPPFLAGS="-D_FILE_OFFSET_BITS=64 -D_GNU_SOURCE -I. -Wno-error=implicit-function-declaration" \
        PROOT_UNBUNDLE_LOADER="$PWD/proot/src/loader" proot loader
)

# Both modes provision Debian with simulated root. Keep the runtime archives
# and Mach-O fixture outside this package manager session.
bash tools/fixtures.sh 9ecb
tar -xzf app/build/fixtures/9ecb* -C "$guest"
rm -f "$guest/etc/resolv.conf"
cp -L /etc/resolv.conf "$guest/etc/resolv.conf"
cp tools/apt.sh "$work/setup/"
gcc -O2 -Wall -Werror -shared -fPIC tools/apt-links.c -o "$work/setup/luminux-apt.so"
proot=(setpriv --no-new-privs "$work/proot/src/proot" --kill-on-exit -r "$guest" -w /
       -b /proc -b /dev/null -b /dev/random -b /dev/urandom -b /dev/zero -b /dev/ptmx -b /dev/pts)
shell=(/usr/bin/env -i HOME=/home/luminux SHELL=/bin/sh PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin
       LANG=C.UTF-8 TERM=xterm-256color /bin/sh)
cat > "$work/setup/setup.sh" <<'SETUP'
set -eu
. /tmp/apt.sh
grep -Eq '^VERSION_ID=(13|"13")$' /etc/os-release
test "$(dpkg --print-architecture)" = arm64
export DEBIAN_FRONTEND=noninteractive
refresh_apt
install_apt --no-install-recommends passwd python3 libstdc++6 tzdata
if ! getent group 1000 >/dev/null; then setup_account groupadd -g 1000 luminux; fi
setup_account useradd -M -N -u 1000 -g 1000 -d /home/luminux -s /bin/sh luminux
mkdir -p /home/luminux /dev/shm
SETUP
"${proot[@]}" -0 -b "$work/setup:/tmp" "${shell[@]}" /tmp/setup.sh

mkdir "$session/shm" "$session/luminux-darling"
cp "$RUNNER_TEMP"/darling-archives/{host-arm64,macho}.tar.xz "$session/luminux-darling/"
cp app/src/main/assets/darwin_{install,runtime,bundle}.py "$session/"
python3 - "$session" <<'PY'
from pathlib import Path
import runpy, sys
runpy.run_path("tools/check-profile.py")["stage_arm64_app"](Path(sys.argv[1]))
PY
cat > "$session/desktop.sh" <<'GUEST'
set -eu
cd "$HOME"
export USER=luminux LOGNAME=luminux
id
case ${LUMINUX_PIDS:-proot} in
    proot) test "$(id -u)" != 0 ;;
    private) test "$(id -u)" = 11001 ;;
    *) echo "Expected private chroot PID namespace" >&2; exit 1 ;;
esac
grep -Eq '^NoNewPrivs:[[:space:]]+1$' /proc/self/status
python3 - <<'SOCKET'
import os, socket, struct, tempfile
with tempfile.TemporaryDirectory(dir="/tmp") as d:
    address = d + "/service"
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
        server.settimeout(2)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        server.bind(address)
        client.bind("")
        client.connect(address)
        client.sendmsg([b"ping"], [], 0, address)
        message, anc, flags, path = server.recvmsg(4, 128)
        assert message == b"ping"
        print("Guest service message delivered. UID matches the local user:", struct.unpack("3i",anc[0][2])[1] == os.getuid())
SOCKET
python3 /tmp/darwin_install.py
test -x "$HOME/.local/opt/luminux-darling/bin/darling"
runtime() { timeout -k 5 180 python3 /tmp/darwin_runtime.py "$@"; }
expect_session() {
    status=$(runtime check)
    echo "$status"
    case "$status" in
        *"session $1") ;;
        *) echo "Expected session $1" >&2; exit 1 ;;
    esac
}
expect_session stopped
test ! -e "$HOME/.luminux-darwin"
runtime inspect /tmp/ReefFixture.app
trap 'runtime shutdown || true' EXIT
result=0
runtime launch /tmp/ReefFixture.app || result=$?
echo "ARM64 Mach-O exited with $result (expected 37)"
if [ "$result" != 37 ]; then
    # Only the generated executable ran, on a disposable Actions account.
    # These diagnostics never leave a device or enter the production UI.
    for file in "$HOME"/.luminux-darwin/private/var/log/dserver.log "$HOME"/.luminux-darwin/private/var/log/launchd.log; do
        if [ -f "$file" ]; then tail -c 4096 "$file"; fi
    done
    exit 1
fi
python3 - <<'CHECK'
import os, sys
sys.path.insert(0, '/tmp')
import darwin_runtime as runtime
info = runtime.read_status(runtime.environment())["container"]
print("Service status", info["mode"], info["running"], flush=True)
proc = runtime.Path("/proc") / str(info["pid"])
for test in (lambda: proc.stat().st_uid == os.getuid(),
             lambda: (proc / "exe").samefile(runtime.DARLING.with_name("darlingserver")),
             lambda: os.readlink(proc / "exe"),
             lambda: runtime.same_namespaces(proc),
             lambda: os.readlink(proc / "ns/mnt"),
             lambda: os.readlink("/proc/self/ns/mnt")):
    try:
        print("Service identity", test(), flush=True)
    except OSError as e:
        print("Service identity", e, flush=True)
CHECK
expect_session running
runtime shutdown
expect_session stopped
python3 /tmp/darwin_runtime.py test
expect_session stopped
trap - EXIT
touch /tmp/darwin-ok
GUEST

if [[ $GUEST_MODE == proot* ]]; then
    identity=1000:1000
    if [[ $GUEST_MODE == proot-user ]]; then
        identity="$(id -u):$(id -g)"
        sed -i "s/^luminux:x:1000:1000:/luminux:x:$identity:/" "$guest/etc/passwd"
        sed -i "s/^luminux:x:1000:/luminux:x:$(id -g):/" "$guest/etc/group"
    fi
    "${proot[@]}" -i "$identity" -b "$session:/tmp" -b "$session/shm:/dev/shm" "${shell[@]}" /tmp/desktop.sh
else
    # Reproduce check-profile.py's Android app layout and session lock.
    # Only the fixed helper enters the namespace. It drops to the Android
    # app UID before executing /bin/sh, including the runtime installer.
    gcc -O2 -Wall -Werror tools/chroot.c -o "$work/chroot-helper"
    base=/data/user/0/app.luminux.android
    sudo mkdir -p /data/user/0
    sudo mkdir "$base"
    sudo chown "$(id -u):$(id -g)" "$base"
    root="$base/no_backup/systems/linux-$(cat /proc/sys/kernel/random/uuid)/rootfs"
    token=$(cat /proc/sys/kernel/random/uuid)
    mkdir -p "$base/files" "$(dirname "$root")"
    mv "$guest" "$root"
    mv "$session" "$base/files/display-$token"
    session="$base/files/display-$token"
    sed 's/^luminux:x:1000:1000:/luminux:x:11001:11001:/' "$root/etc/passwd" > "$session/passwd"
    python3 - "$session/lease" "$base" "$work/chroot-helper" "$root" "$token" <<'PY'
import fcntl, os, subprocess, sys
lease_path, base, helper, root, token = sys.argv[1:]
owner = f"{os.getuid()}:{os.getgid()}"
with open(lease_path, "xb") as lease:
    fcntl.lockf(lease, fcntl.LOCK_EX, 1)
    try:
        subprocess.run(["sudo", "chown", "-hR", "11001:11001", base], check=True)
        subprocess.run(["sudo", helper, "desktop-browser", root, token], check=True, timeout=900)
    finally:
        subprocess.run(["sudo", "chown", "-hR", owner, base], check=True)
for mount in ("tmp", "proc", "dev"):
    if os.path.ismount(os.path.join(root, mount)):
        sys.exit(f"Leaked guest mount: {mount}")
PY
fi
test -f "$session/darwin-ok"
echo "Debian 13 ARM64 $GUEST_MODE guest passed."
