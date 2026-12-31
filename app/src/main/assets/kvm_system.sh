#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs only behind the guest kernel. No Android shell commands or RPC.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8
runtime=/opt/luminux-runtime
seed=$runtime/opt/seed
graphics=/usr/local/lib/luminux/kvm_graphics.sh

if [[ ${1:-} == user ]]; then
    cd "$HOME"
    [[ $(id -u) -ge 10000 && -w . ]]
    export DISPLAY=:1 XDG_RUNTIME_DIR=/run/user/$(id -u)
    export XDG_CACHE_HOME=/var/lib/luminux/cache XDG_CONFIG_HOME=/var/lib/luminux/config
    export XDG_DATA_HOME=/var/lib/luminux/data XDG_STATE_HOME=/var/lib/luminux/state
    export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
    export LUMINUX_SYSTEM_GUEST=1
    unshare --user --map-root-user --pid --fork --net true
    "$graphics" display &
    display=$!
    for i in {1..300}; do
        kill -0 "$display"
        if [[ -S "$XDG_RUNTIME_DIR/screen" ]] && xdpyinfo >/dev/null 2>&1; then break; fi
        sleep .1
    done
    xdpyinfo >/dev/null
    socat "OPEN:$3,rdwr" "UNIX-CONNECT:$XDG_RUNTIME_DIR/screen" &
    openbox >/dev/null 2>&1 &
    "$graphics" session || echo 'Wayland unavailable' >"$XDG_RUNTIME_DIR/luminux-graphics"
    if [[ -f "$XDG_RUNTIME_DIR/luminux-windows" ]]; then
        export WAYLAND_DISPLAY=wayland-luminux XDG_SESSION_TYPE=wayland QT_QPA_PLATFORM='wayland;xcb'
        export GDK_BACKEND=wayland,x11 MOZ_ENABLE_WAYLAND=1 ELECTRON_OZONE_PLATFORM_HINT=auto
    fi
    dbus-update-activation-environment --systemd DISPLAY XDG_DATA_HOME XDG_CONFIG_HOME XDG_CACHE_HOME XDG_STATE_HOME ${WAYLAND_DISPLAY:+WAYLAND_DISPLAY} || true
    exec python3 -I /usr/local/lib/kvm_agent.py "$2"
fi

[[ $(id -u) == 0 ]]
uid=$(tr ' ' '\n' </proc/cmdline | sed -n 's/^luminux.uid=//p')
[[ $uid =~ ^[1-9][0-9]{4,8}$ ]]
port() {
    local p
    for p in /sys/class/virtio-ports/vport*; do
        if [[ -r $p/name && $(cat "$p/name") == org.luminux."$1" ]]; then
            echo "/dev/${p##*/}"
            return
        fi
    done
    return 1
}
for i in {1..200}; do
    control=$(port control || :)
    rfb=$(port rfb || :)
    if [[ -c $control && -c $rfb && -d /sys/class/net/eth0 ]]; then break; fi
    sleep .1
done
[[ -c $control && -c $rfb && -d /sys/class/net/eth0 ]]
progress() { printf '{"event":"stage","stage":"%s"}\n' "$1" >"$control"; }

if [[ ${1:-} == desktop ]]; then
    trap 'sync; systemctl --no-block poweroff' EXIT
    [[ $(id -u luminux) == "$uid" && $(id -g luminux) == "$uid" ]]
    progress desktop
    "$graphics" provision luminux
    for disk in /sys/block/vd*; do
        if [[ -r "$disk/serial" && $(cat "$disk/serial") == luminux-program ]]; then
            mkdir -p /opt/app
            mount -t squashfs -o ro,nosuid,nodev "/dev/${disk##*/}" /opt/app
        fi
    done
    mount -t 9p -o trans=virtio,version=9p2000.L,cache=mmap,access=client,msize=262144,nosuid,nodev luminux-home /home/luminux
    [[ $(stat -c %u /home/luminux) == "$uid" ]]
    chown "$uid:$uid" "$control" "$rfb"
    chmod 0600 "$control" "$rfb"
    install -d -m 700 -o "$uid" -g "$uid" /var/lib/luminux/{cache,config,data,state}
    systemctl start "user@$uid.service"
    # HOME includes untrusted dotfiles. Never source a profile as guest root.
    setpriv --reuid="$uid" --regid="$uid" --init-groups env -i HOME=/home/luminux \
        USER=luminux LOGNAME=luminux SHELL=/bin/bash /bin/bash "$0" user "$control" "$rfb"
    exit
fi

[[ $$ == 1 ]]
trap 'progress failed || true; sync; "$runtime/usr/bin/busybox" poweroff -f' EXIT
export DEBIAN_FRONTEND=noninteractive
mkdir -p /dev/pts /dev/shm /run /tmp /home/luminux /etc/systemd/system/multi-user.target.wants
mount -t tmpfs -o mode=0755,nodev,nosuid tmpfs /run
mount -t tmpfs -o mode=1777,nodev,nosuid tmpfs /tmp
mount -t tmpfs -o mode=1777,nodev,nosuid tmpfs /dev/shm
mount -t devpts -o mode=0620,gid=5,ptmxmode=0666 devpts /dev/pts
ln -sfn /proc/self/fd /dev/fd
chmod 666 /dev/null /dev/zero /dev/ptmx /dev/urandom /dev/random
echo luminux-vm >/etc/hostname
printf '127.0.0.1 localhost luminux-vm\n::1 localhost\n' >/etc/hosts
rm -f /etc/resolv.conf
echo 'nameserver 10.0.2.3' >/etc/resolv.conf
# Stage first boot from APT-verified archives on the separate, immutable
# disk. A power cut can resume dpkg, never recreate the user's ext4 image.
if [[ ! -f /var/lib/luminux/provisioned-v1 ]]; then
    progress installing
    printf '#!/bin/sh\nexit 101\n' >/usr/sbin/policy-rc.d
    chmod 755 /usr/sbin/policy-rc.d
    dpkg --configure -a || true
    apt-get -y -o Dpkg::Options::=--force-confold -o Dir::Etc::SourceList=- -o Dir::Etc::SourceParts=- --no-install-recommends \
        install "$seed"/pool/*.deb
    rm -f /usr/sbin/policy-rc.d
    if ! id luminux &>/dev/null; then
        getent group "$uid" >/dev/null || groupadd -g "$uid" luminux
        useradd --no-create-home --uid "$uid" --gid "$uid" --shell /bin/bash --home-dir /home/luminux luminux
    fi
    [[ $(id -u luminux) == "$uid" ]]
    # Signed trixie repositories. FEX may enable amd64 alongside arm64.
    sed -i 's|http://deb.debian.org/|https://deb.debian.org/|g' /etc/apt/sources.list.d/debian.sources
    mkdir -p /var/lib/luminux
    touch /var/lib/luminux/provisioned-v1
fi
progress starting
mkdir -p /usr/lib/modules /usr/local/lib/luminux
mount --bind "$runtime/usr/lib/modules" /usr/lib/modules
install -m 755 "$seed/kvm_services.sh" /usr/local/sbin/luminux-services
install -m 755 "$seed/kvm_fex.sh" /usr/local/sbin/kvm-fex
install -m 644 "$seed"/kvm_{agent,apps,bench,fex}.py /usr/local/lib/
install -m 755 "$seed"/kvm_graphics.{py,sh} "$seed/kvm_t3.py" /usr/local/lib/luminux/
install -m 755 "$seed/kvm_system.sh" /usr/local/sbin/luminux-session
printf 'luminux ALL=(root) NOPASSWD: /usr/local/sbin/luminux-services\n' >/etc/sudoers.d/luminux
chmod 440 /etc/sudoers.d/luminux
visudo -cf /etc/sudoers
ip link set lo up
[ ! -e /proc/sys/net/ipv6/conf/eth0/disable_ipv6 ] || echo 1 >/proc/sys/net/ipv6/conf/eth0/disable_ipv6
ip link set eth0 up
ip addr add 10.0.2.15/24 dev eth0
ip route add default via 10.0.2.2
# Only the QEMU DNS proxy may be contacted through the host alias.
ip rule add priority 50 to 10.0.2.3/32 ipproto udp dport 53 lookup main
ip rule add priority 51 to 10.0.2.3/32 ipproto tcp dport 53 lookup main
# A guest-local container bridge may have a more specific route.
# Never use the external default route for these private destinations.
ip rule add priority 48 to 172.17.0.0/16 lookup main suppress_prefixlength 0
ip rule add priority 49 to 10.88.0.0/16 lookup main suppress_prefixlength 0
ip rule add priority 52 to 10.0.0.0/8 prohibit
ip rule add priority 53 to 172.16.0.0/12 prohibit
ip rule add priority 54 to 192.168.0.0/16 prohibit
ip rule add priority 55 to 169.254.0.0/16 prohibit
cat >/etc/systemd/system/luminux.service <<'UNIT'
[Unit]
Description=Luminux workspace
After=systemd-user-sessions.service dbus.service network.target
Wants=dbus.service
[Service]
Type=simple
ExecStart=/usr/local/sbin/luminux-session desktop
TimeoutStopSec=10
StandardOutput=journal+console
StandardError=journal+console
UNIT
ln -sfn ../luminux.service /etc/systemd/system/multi-user.target.wants/luminux.service
# The base's root account remains locked. No SSH, serial or network logins.
trap - EXIT
exec /sbin/init
