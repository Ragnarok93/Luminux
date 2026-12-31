#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# This file executes only inside the ARM64 VM. No shared directories.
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
    for i in $(busybox seq 100); do
        for disk in /sys/block/vd*; do
            [ -r "$disk/serial" ] || continue
            if [ "$(busybox cat "$disk/serial")" = luminux-root ]; then
                device=/dev/${disk##*/}
                break 2
            fi
        done
        busybox sleep .1
    done
    busybox mount -o ro,nodev,nosuid -t squashfs "$device" /root
    for fs in sys proc dev; do busybox mount -o move "/$fs" "/root/$fs"; done
    exec busybox switch_root /root /usr/local/sbin/kvm-init
fi

export PATH=/usr/local/bin:/usr/bin:/usr/sbin:/opt/app
if [ "${1:-}" = session ]; then
    cd "$HOME"
    # Exercise the real unprivileged user/PID/network namespace path.
    unshare --user --map-root-user --pid --fork --net /usr/bin/true
    echo LUMINUX_GUEST_NAMESPACES
    socket=$XDG_RUNTIME_DIR/screen
    Xtigervnc :1 -geometry 1280x720 -depth 24 -nolisten tcp -rfbport -1 \
        -rfbunixpath "$socket" -SecurityTypes None -AcceptCutText=0 -SendCutText=0 \
        -SetPrimary=0 -SendPrimary=0 -noreset &
    xpid=$!
    for i in $(seq 300); do
        kill -0 "$xpid"
        if [ -S "$socket" ] && xdpyinfo >/dev/null 2>&1; then break; fi
        sleep .1
    done
    [ -S "$socket" ] && xdpyinfo >/dev/null || exit 1
    echo LUMINUX_GUEST_X11
    socat "OPEN:$3,rdwr" "UNIX-CONNECT:$socket" &
    openbox >/dev/null 2>&1 &
    exec /usr/bin/python3 -I /usr/local/lib/kvm_agent.py "$2" </dev/null >/dev/null 2>&1
fi

echo LUMINUX_GUEST_ROOT
[ "$$" -eq 1 ] || exit 1
power_down() {
    # Only PID 1 in this booted image runs this trap. Stop the disposable
    # account before the kernel detaches its read-only virtio disks.
    echo LUMINUX_GUEST_STOP
    for signal in TERM KILL; do
        for pid in $(find /proc -maxdepth 1 -type d -uid 1000 -name '[0-9]*' -printf '%f '); do
            kill -"$signal" "$pid" 2>/dev/null || :
        done
        sleep .3
    done
    busybox poweroff -f
}
trap power_down EXIT
busybox hostname luminux-vm
for disk in /sys/block/vd*; do
    if [ "$(cat "$disk/serial")" = luminux-program ]; then
        busybox mount -o ro,nodev,nosuid -t squashfs "/dev/${disk##*/}" /opt/app
        echo LUMINUX_GUEST_APP
    fi
done
busybox mount -t tmpfs -o nodev,nosuid,mode=0755,size=32m tmpfs /run
busybox mount -t tmpfs -o nodev,nosuid,mode=1777,size=128m tmpfs /tmp
busybox mount -t tmpfs -o nodev,nosuid,mode=0755,size=40% tmpfs /home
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
chown 1000:1000 "$control" "$rfb"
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
export LANG=C.UTF-8 HOME=/home/agent XDG_RUNTIME_DIR=/run/agent USER=agent LOGNAME=agent DISPLAY=:1
mkdir -m 0700 "$HOME" "$XDG_RUNTIME_DIR"
chown 1000:1000 "$HOME" "$XDG_RUNTIME_DIR"
setpriv --reuid=1000 --regid=1000 --clear-groups --no-new-privs \
    dbus-run-session -- /usr/local/sbin/kvm-init session "$control" "$rfb"
