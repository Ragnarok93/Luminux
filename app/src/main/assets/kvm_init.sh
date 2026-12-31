#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# This file executes only inside the ARM64 VM. The sole share is live Home.
set -eu
if [ "${1:-}" = early ]; then
    export PATH=/bin
    busybox mount -t devtmpfs dev /dev
    exec </dev/console >/dev/console 2>&1
    echo LUMINUX_GUEST_KERNEL
    busybox mount -t proc proc /proc
    busybox mount -t sysfs sys /sys
    for driver in /drivers/*.ko; do busybox insmod "$driver"; done
    # Virtio MMIO enumeration order can change across guest kernels.
    device= state= full=
    if busybox grep -qw 'luminux.system=1' /proc/cmdline; then full=1; fi
    for i in $(busybox seq 150); do
        for disk in /sys/block/vd*; do
            [ -r "$disk/serial" ] || continue
            case "$(busybox cat "$disk/serial")" in
                luminux-root) device=/dev/${disk##*/} ;;
                luminux-state) state=/dev/${disk##*/} ;;
            esac
        done
        if [ -b "$device" ] && { [ -z "$full" ] || [ -b "$state" ]; }; then break; fi
        busybox sleep .1
    done
    [ -b "$device" ] || exit 1
    if [ "$full" = 1 ]; then
        [ -b "$state" ] || exit 1
        # Never format a disk from the guest. Unknown or damaged data
        # cannot silently turn into a fresh workspace.
        busybox mount -t ext4 -o noatime,discard,errors=remount-ro "$state" /root
        busybox mkdir -p /root/opt/luminux-runtime
        busybox mount -o ro,nodev,nosuid -t squashfs "$device" /root/opt/luminux-runtime
        seed=/root/opt/luminux-runtime/opt/seed
        if [ ! -f /root/.luminux-base ]; then
            busybox tar -xzf "$seed/base.tgz" -C /root
            busybox touch /root/.luminux-base
        fi
        for fs in sys proc dev; do busybox mount -o move "/$fs" "/root/$fs"; done
        exec busybox switch_root /root /bin/bash /opt/luminux-runtime/opt/seed/kvm_system.sh
    fi
    busybox mount -o ro,nodev,nosuid -t squashfs "$device" /root
    for fs in sys proc dev; do busybox mount -o move "/$fs" "/root/$fs"; done
    exec busybox switch_root /root /usr/local/sbin/kvm-init
fi

export PATH=/usr/local/bin:/usr/bin:/usr/sbin:/opt/app
if [ "${1:-}" = session ]; then
    cd "$HOME"
    [ -w . ] && [ -x . ] || exit 1
    # Exercise the real unprivileged user/PID/network namespace path.
    unshare --user --map-root-user --pid --fork --net /usr/bin/true
    echo LUMINUX_GUEST_NAMESPACES
    socket=$XDG_RUNTIME_DIR/screen
    # Share the workspace's software retry if an advertised render node
    # cannot initialize a display. Keep the private X11 path for X-only apps.
    /bin/sh /usr/local/lib/luminux/kvm_graphics.sh display &
    xpid=$!
    for i in $(seq 300); do
        kill -0 "$xpid"
        if [ -S "$socket" ] && xdpyinfo >/dev/null 2>&1; then break; fi
        sleep .1
    done
    [ -S "$socket" ] && xdpyinfo >/dev/null || exit 1
    echo LUMINUX_GUEST_X11
    if grep -qw 'luminux.integrated=1' /proc/cmdline; then
        export LUMINUX_INTEGRATED=1
        /bin/sh /usr/local/lib/luminux/kvm_graphics.sh session || :
        if [ -f "$XDG_RUNTIME_DIR/luminux-windows" ]; then
            export WAYLAND_DISPLAY=wayland-luminux XDG_SESSION_TYPE=wayland
            export GDK_BACKEND=wayland,x11 ELECTRON_OZONE_PLATFORM_HINT=auto
        fi
    fi
    socat "OPEN:$3,rdwr" "UNIX-CONNECT:$socket" &
    openbox >/dev/null 2>&1 &
    exec /usr/bin/python3 -I /usr/local/lib/kvm_agent.py "$2" </dev/null >/dev/null 2>&1
fi

echo LUMINUX_GUEST_ROOT
[ "$$" -eq 1 ] || exit 1
uid= mounted=
power_down() {
    # Stop writers in this VM before flushing and releasing the Home export.
    set +e
    echo LUMINUX_GUEST_STOP
    if [ "$mounted" = yes ]; then
        for signal in TERM KILL; do
            for pid in $(find /proc -maxdepth 1 -type d -uid "$uid" -name '[0-9]*' -printf '%f '); do
                kill -"$signal" "$pid" 2>/dev/null || :
            done
            sleep .3
        done
        sync -f /home/luminux || echo LUMINUX_GUEST_SYNC_FAILED
        busybox umount /home/luminux || echo LUMINUX_GUEST_UMOUNT_FAILED
    fi
    busybox poweroff -f
}
trap power_down EXIT
uid=$(tr ' ' '\n' </proc/cmdline | sed -n 's/^luminux[.]uid=//p')
case "$uid" in ''|0*|*[!0-9]*) exit 1 ;; esac
[ "${#uid}" -le 10 ] && [ "$uid" -ge 10000 ] && [ "$uid" -le 2147483647 ] || exit 1
busybox hostname luminux-vm
for disk in /sys/block/vd*; do
    if [ "$(cat "$disk/serial")" = luminux-program ]; then
        busybox mount -o ro,nodev,nosuid -t squashfs "/dev/${disk##*/}" /opt/app
        echo LUMINUX_GUEST_APP
    fi
done
busybox mount -t tmpfs -o nodev,nosuid,mode=0755,size=32% tmpfs /run
busybox mount -t tmpfs -o nodev,nosuid,mode=1777,size=24% tmpfs /tmp
# Use the desktop account's actual numeric identity. Never change ownership
# or modes in Home, and never fall back to a similarly named local directory.
busybox mount -t 9p -o trans=virtio,version=9p2000.L,cache=mmap,access=client,msize=262144,nosuid,nodev \
    luminux-home /home/luminux
mounted=yes
[ "$(stat -c %u /home/luminux)" = "$uid" ] || exit 1
echo LUMINUX_GUEST_HOME
cp /etc/passwd /etc/group /run/
echo "luminux:x:$uid:$uid:Luminux:/home/luminux:/bin/bash" >>/run/passwd
echo "luminux:x:$uid:" >>/run/group
busybox mount -o bind /run/passwd /etc/passwd
busybox mount -o bind /run/group /etc/group
mkdir -p /dev/pts /dev/shm
busybox mount -t devpts -o mode=0620,gid=5,ptmxmode=0666 devpts /dev/pts
busybox mount -t tmpfs -o nodev,nosuid,mode=1777,size=256m tmpfs /dev/shm
chmod 666 /dev/null /dev/zero /dev/urandom /dev/random /dev/ptmx
ln -s /proc/self/fd /dev/fd
mkdir -m 1777 /tmp/.X11-unix /tmp/.ICE-unix
tr -d '-' </proc/sys/kernel/random/uuid >/run/machine-id
ip link set lo up
# Discover named ports instead of assuming enumeration order.
control= rfb=
for i in $(seq 200); do
    for port in /sys/class/virtio-ports/vport*; do
        [ -f "$port/name" ] || continue
        case "$(cat "$port/name")" in
            org.luminux.control) control=/dev/${port##*/} ;;
            org.luminux.rfb) rfb=/dev/${port##*/} ;;
        esac
    done
    if [ -c "$control" ] && [ -c "$rfb" ] && [ -d /sys/class/net/eth0 ]; then break; fi
    sleep .1
done
chown "$uid:$uid" "$control" "$rfb"
/bin/sh /usr/local/lib/luminux/kvm_graphics.sh temporary luminux
[ ! -e /proc/sys/net/ipv6/conf/eth0/disable_ipv6 ] || echo 1 >/proc/sys/net/ipv6/conf/eth0/disable_ipv6
ip addr add 10.0.2.15/24 dev eth0
ip link set eth0 up
ip route add default via 10.0.2.2
# QEMU user networking aliases host loopback on the virtual subnet. Only
# the built-in DNS proxy should be a destination. IPv6 loopback stays on.
ip rule add priority 50 to 10.0.2.3/32 ipproto udp dport 53 lookup main
ip rule add priority 51 to 10.0.2.3/32 ipproto tcp dport 53 lookup main
ip rule add priority 52 to 10.0.0.0/8 prohibit
ip rule add priority 53 to 172.16.0.0/12 prohibit
ip rule add priority 54 to 192.168.0.0/16 prohibit
ip rule add priority 55 to 169.254.0.0/16 prohibit
export LANG=C.UTF-8 HOME=/home/luminux USER=luminux LOGNAME=luminux DISPLAY=:1
export XDG_RUNTIME_DIR=/run/agent XDG_CACHE_HOME=/tmp/kvm-cache
export XDG_CONFIG_HOME=/run/agent/config XDG_DATA_HOME=/run/agent/data
for dir in "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"; do
    mkdir -m 0700 "$dir"
    chown "$uid:$uid" "$dir"
done
setpriv --reuid="$uid" --regid="$uid" --clear-groups --no-new-privs \
    dbus-run-session -- /usr/local/sbin/kvm-init session "$control" "$rfb"
