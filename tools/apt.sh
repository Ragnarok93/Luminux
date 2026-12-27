# A private /tmp exists only for this package operation. Limit the glibc
# loader option to dpkg itself. No changes to the installed package manager,
# maintainer scripts, app environment or desktop sessions.
set -eu

refresh_apt() {
    # Older Luminux extractions stamped archived Release files with the
    # installation time. A mirror can then return 304 for an expired index.
    # Clear only the HTTP timestamp. APT still needs the signed contents
    # to detect a rollback, even when a download is interrupted.
    for release in /var/lib/apt/lists/*_InRelease /var/lib/apt/lists/*_Release /var/lib/apt/lists/*_Release.gpg; do
        [ -f "$release" ] && [ ! -L "$release" ] || continue
        touch -chm -d @0 -- "$release"
    done
    if apt-get -o APT::Update::Error-Mode=any -o Acquire::http::No-Cache=true \
        -o Acquire::https::No-Cache=true -o Acquire::Retries=2 update; then
        return 0
    else
        status=$?
        echo "Could not refresh package lists. Check the network and retry this action." >&2
        echo "If a release is expired or not yet valid, check Android's automatic date and time. Current UTC: $(date -u)." >&2
        return "$status"
    fi
}

if [ -f /tmp/luminux-apt.so ]; then
    cat > /tmp/luminux-dpkg <<'DPKG'
#!/bin/sh
exec /lib/ld-linux-aarch64.so.1 --preload /tmp/luminux-apt.so /usr/bin/dpkg "$@"
DPKG
    chmod 700 /tmp/luminux-dpkg
    printf '%s\n' 'Dir::Bin::dpkg "/tmp/luminux-dpkg";' > /tmp/luminux-apt.conf
    export APT_CONFIG=/tmp/luminux-apt.conf
fi
