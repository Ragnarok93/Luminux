# The app binds a private /tmp only for this package operation.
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

install_apt() {
    # A failed preinst may leave dependents unpacked but their library
    # missing. Resolve that state before asking APT for the desktop. Never
    # let the resolver drop installed packages as a shortcut to recovery.
    if ! apt-get -q check; then
        echo "Repairing incomplete package dependencies before installation."
        apt-get -o Dpkg::Use-Pty=0 -y --no-remove --no-install-recommends --fix-broken install
        apt-get -q check
    fi
    apt-get -o Dpkg::Use-Pty=0 -y --no-remove install "$@"
}

setup_account() {
    if [ -f /tmp/luminux-apt.so ]; then
        LD_PRELOAD=/tmp/luminux-apt.so "$@"
    else
        "$@"
    fi
}

if [ -f /tmp/luminux-apt.so ]; then
    # Unlike ld.so --preload, this reaches dpkg-divert and dpkg-statoverride
    # when maintainer scripts exec them, including by absolute path. Only
    # dpkg's guest process tree and setup account tools inherit the library.
    cat > /tmp/luminux-dpkg <<'DPKG'
#!/bin/sh
export LD_PRELOAD=/tmp/luminux-apt.so
exec /usr/bin/dpkg "$@"
DPKG
    chmod 700 /tmp/luminux-dpkg
    printf '%s\n' 'Dir::Bin::dpkg "/tmp/luminux-dpkg";' > /tmp/luminux-apt.conf
    export APT_CONFIG=/tmp/luminux-apt.conf
fi
