# A private /tmp exists only for this package operation. Limit the glibc
# loader option to dpkg itself. No changes to the installed package manager,
# maintainer scripts, app environment or desktop sessions.
set -eu
if [ -f /tmp/luminux-apt.so ]; then
    cat > /tmp/luminux-dpkg <<'DPKG'
#!/bin/sh
exec /lib/ld-linux-aarch64.so.1 --preload /tmp/luminux-apt.so /usr/bin/dpkg "$@"
DPKG
    chmod 700 /tmp/luminux-dpkg
    printf '%s\n' 'Dir::Bin::dpkg "/tmp/luminux-dpkg";' > /tmp/luminux-apt.conf
    export APT_CONFIG=/tmp/luminux-apt.conf
fi
