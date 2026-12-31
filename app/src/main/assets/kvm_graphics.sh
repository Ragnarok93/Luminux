#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Guest only. The worker never uses this file to modify an Android device.
set -eu
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin LC_ALL=C
node=/dev/dri/renderD128
port=
t3=
for item in /sys/class/virtio-ports/vport*; do
    [ -r "$item/name" ] || continue
    if [ "$(cat "$item/name")" = org.luminux.windows ]; then
        port=/dev/${item##*/}
    elif [ "$(cat "$item/name")" = org.luminux.t3 ]; then
        t3=/dev/${item##*/}
    fi
done

if [ "${1:-}" = provision ] || [ "${1:-}" = temporary ]; then
    [ "$(id -u)" = 0 ] || exit 64
    uid=$(id -u luminux)
    [ "$uid" -ge 10000 ] && [ "${2:-}" = luminux ] || exit 64
    grep -qw "luminux[.]uid=$uid" /proc/cmdline || exit 64
    if [ "$1" = provision ]; then
        grep -qw 'luminux[.]system=1' /proc/cmdline || exit 64
    else
        [ "$(cat /proc/1/comm)" = kvm-init ] || [ -f /usr/local/sbin/kvm-init ] || exit 64
    fi
    if [ -c "$t3" ] && [ ! -L "$t3" ]; then
        chown "$uid" "$t3" && chmod 0600 "$t3"
    fi
    # This runs after udev enumerates virtio ports and before the user starts.
    # Never grant access to a physical DRM adapter or a primary (card*) node.
    if [ "$1" = provision ]; then
        modprobe virtio_gpu 2>/dev/null || :
        udevadm settle --timeout=3 2>/dev/null || :
    fi
    if [ -c "$port" ] && [ ! -L "$port" ]; then
        chown "$uid" "$port" && chmod 0600 "$port"
    fi
    if [ -c "$node" ] && [ ! -L "$node" ] &&
        [ "$(readlink -f /sys/class/drm/renderD128/device/driver)" = /sys/bus/virtio/drivers/virtio_gpu ]; then
        chown "$uid" "$node" && chmod 0600 "$node"
    fi
    exit 0
fi

[ "$(id -u)" -ne 0 ] && [ -d "${XDG_RUNTIME_DIR:-}" ] || exit 64
dir=$XDG_RUNTIME_DIR
if [ "${1:-}" = display ]; then
    set -- :1 -geometry 1280x720 -depth 24 -nolisten tcp -rfbport -1 \
        -rfbunixpath "$dir/screen" -SecurityTypes None -AcceptCutText=0 -SendCutText=0 \
        -SetPrimary=0 -SendPrimary=0 -noreset
    if Xtigervnc -help 2>&1 | grep -qi -- '-rendernode'; then
        if [ -c "$node" ] && [ -r "$node" ] && [ -w "$node" ]; then
            Xtigervnc "$@" -rendernode "$node" &
            server=$!
            trap 'kill "$server" 2>/dev/null || :; exit 0' TERM INT
            for i in $(seq 100); do
                kill -0 "$server" 2>/dev/null || break
                if [ -S "$dir/screen" ] && timeout 1 xdpyinfo >/dev/null 2>&1; then
                    wait "$server"
                    exit 0
                fi
                sleep .08
            done
            kill "$server" 2>/dev/null || :
            wait "$server" 2>/dev/null || :
            trap - TERM INT
            rm -f "$dir/screen"
        fi
        # Empty path explicitly disables auto-selection of the failed device.
        set -- "$@" -rendernode ""
    fi
    exec Xtigervnc "$@"
fi
[ "${1:-}" = session ] || exit 64

# The VNC viewer remains the fallback for X11-only programs. A successful
# compositor round-trip, not a Waypipe process or socket alone, enables apps.
rm -f "$dir/luminux-windows"
if [ -c "$port" ] && [ -r "$port" ] && [ -w "$port" ]; then
    export WAYLAND_DISPLAY=wayland-luminux
    /usr/bin/python3 -I /usr/local/lib/luminux/kvm_graphics.py guest "$port" \
        </dev/null >/dev/null 2>&1 &
    bridge=$!
    for i in $(seq 50); do
        kill -0 "$bridge" 2>/dev/null || break
        [ ! -S "$dir/$WAYLAND_DISPLAY" ] || break
        sleep .04
    done
    if [ -S "$dir/$WAYLAND_DISPLAY" ] &&
        timeout -k 1 3 wayland-info 2>/dev/null | grep 'xdg_wm_base' >/dev/null &&
        kill -0 "$bridge" 2>/dev/null; then
        : > "$dir/luminux-windows"
    else
        kill "$bridge" 2>/dev/null || :
        wait "$bridge" 2>/dev/null || :
    fi
fi

# The temporary session has no workspace diagnostics dashboard. Skip the
# extra rendering probes once the compositor check has selected a route.
[ "${LUMINUX_INTEGRATED:-}" != 1 ] || exit 0

renderer() {
    result=$(timeout -k 1 3 "$@" 2>/dev/null | sed -n 's/^OpenGL renderer string: //p' | head -c 100)
    case "$result" in
        '') printf '%s' unverified ;;
        *llvmpipe*|*lavapipe*|*softpipe*|*swrast*|*SwiftShader*|*software*)
            printf 'software (%s)' "$result" ;;
        *) printf '%s' "$result" ;;
    esac
}
{
    if [ -f "$dir/luminux-windows" ]; then
        printf 'Wayland %s | ' "$(renderer wflinfo -p wayland -a gles2)"
    else
        printf 'Wayland unavailable | '
    fi
    printf 'VNC %s' "$(renderer glxinfo -B)"
    if [ -c "$node" ]; then
        export WAFFLE_GBM_DEVICE=$node
        printf ' | GPU %s' "$(renderer wflinfo -p gbm -a gles2)"
    fi
    printf '\n'
} > "$dir/luminux-graphics"
