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

# Only the Android manager starts this helper, in an operation-private /tmp.
# Keep the plan local. Android never downloads guest URLs or mounts its
# download cache. Each new transaction resolves versions from APT again.
luminux_cache_round=0
stage_apt_archives() {
    [ "${LUMINUX_APT_CACHE:-}" = 1 ] && [ "$luminux_cache_round" -lt 10 ] || return 1
    luminux_cache_round=$((luminux_cache_round+1))
    request=/tmp/luminux-cache-$luminux_cache_round
    plan_command=$1
    shift
    "$plan_command" -o Acquire::ForceHash=SHA256 --print-uris "$@" > "$request.plan" 2>/dev/null || return 1
    grep -q ' SHA256:' "$request.plan" || return 1
    ( : > "$request.go" ) || return 1
    # A failed or slow cache must never prevent a normal package install.
    # On timeout use APT's usual archives directory, away from late writes.
    retries=0
    while [ ! -f "$request.ready" ]; do
        if [ "$retries" -ge 300 ] || { [ "$retries" -ge 20 ] && [ ! -f "$request.working" ]; }; then
            luminux_cache_round=10
            return 1
        fi
        retries=$((retries+1))
        sleep .1 || return 1
    done
}

install_apt() {
    # A failed preinst may leave dependents unpacked but their library
    # missing. Resolve that state before asking APT for the desktop. Never
    # let the resolver drop installed packages as a shortcut to recovery.
    if ! apt-get -q check; then
        if [ "${luminux_live:-}" = 1 ]; then
            echo "Repair the existing package database before installing apps." >&2
            exit 100
        fi
        echo "Repairing incomplete package dependencies before installation."
        apt-get -o Dpkg::Use-Pty=0 -y --no-remove --no-install-recommends --fix-broken install
        apt-get -q check
    fi
    if stage_apt_archives apt-get -o Dir::Cache::archives=/tmp/ -y --no-remove install "$@"; then
        set -- -o Dir::Cache::archives=/tmp/ -o APT::Keep-Downloaded-Packages=true "$@"
    fi
    apt-get -o Dpkg::Use-Pty=0 -y --no-remove install "$@"
}

store_refresh() {
    export DEBIAN_FRONTEND=noninteractive
    [ "$(dpkg --print-architecture)" = arm64 ] || exit 100
    # Limit this transaction even when a user has enabled foreign
    # architectures. Keep the existing per-operation dpkg wrapper.
    export APT_CONFIG=/tmp/luminux-apt.conf
    cat >> "$APT_CONFIG" <<'ARCH'
APT::Architecture "arm64";
#clear APT::Architectures;
APT::Architectures { "arm64"; };
Dpkg::Options { "--force-confold"; };
APT::Get::allow-downgrades "false";
APT::Get::allow-change-held-packages "false";
APT::Get::AllowUnauthenticated "false";
ARCH
    if [ "${luminux_live:-}" = 1 ]; then
        echo LUMINUX_STORE_REFRESH
        refresh_apt || exit 101
    else
        refresh_apt
    fi
}

# APT supports names that can also be patterns or removal operations. Only
# proceed for a real ARM64 binary with a current signed index entry. $1
# is argv, never script text. APT can still fetch architecture-independent
# dependencies such as fonts, documentation and shared application data.
install_store_package() {
    requested="$1"
    unavailable() {
        echo "No ARM64 version of this app is available. Use Refresh packages to update the catalog." >&2
        exit 100
    }
    case "$requested" in
        ''|?|*[!a-z0-9.+-]*|[!a-z0-9]*|*[!a-z0-9]) unavailable ;;
    esac
    store_refresh
    apt-cache pkgnames "$requested" | grep -Fx -- "$requested" >/dev/null || unavailable
    version=$(apt-cache --no-all-versions show "$requested:arm64" | awk -v requested="$requested" '
        BEGIN { RS=""; FS="\n" }
        {
            name=version=arch=file=hash=""
            for (i=1; i<=NF; i++) {
                if ($i ~ /^Package: /) name=substr($i,10)
                if ($i ~ /^Architecture: /) arch=substr($i,15)
                if ($i ~ /^Version: /) version=substr($i,10)
                if ($i ~ /^Filename: /) file=substr($i,11)
                if ($i ~ /^SHA256: /) hash=substr($i,9)
            }
            if (name==requested && arch=="arm64" && file ~ /_arm64[.]deb$/ &&
                length(hash)==64 && hash ~ /^[[:xdigit:]]+$/) {
                print version
                exit
            }
        }')
    test -n "$version" || unavailable
    if [ "${luminux_live:-}" = 1 ]; then echo LUMINUX_STORE_INSTALL; fi
    set -- "$requested:arm64=$version"
    # Native Cutefish has no inner X server. Debian's minimal LibreOffice
    # packages omit the GTK3 Wayland backend with --no-install-recommends.
    case "$requested" in
        libreoffice|libreoffice-writer|libreoffice-calc|libreoffice-impress|libreoffice-draw|libreoffice-math|libreoffice-base)
            set -- "$@" libreoffice-gtk3:arm64 ;;
    esac
    install_apt --no-install-recommends "$@"
    installed=$(dpkg-query -W -f='${db:Status-Status} ${Architecture} ${Version}' "$requested:arm64")
    if [ "$installed" != "installed arm64 $version" ]; then
        echo "Could not verify the installed ARM64 version of $requested." >&2
        exit 100
    fi
    echo "Verified $requested $version (ARM64)."
}

# Keep both nightly repositories outside Debian's configured sources.
# Read each signed index separately so one feed cannot replace the other's
# packages. Resolve dependencies against the user's ordinary Debian lists.
reef_sync() (
    set -eu
    [ "$(dpkg --print-architecture)" = arm64 ] || exit 100
    mode=$1
    state=/var/lib/luminux-reef
    if [ "$mode" != install ]; then
        [ -f "$state/managed" ] && [ -x /usr/bin/reef ] || exit 0
    fi
    export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
    echo LUMINUX_STORE_REEF
    work=$(mktemp -d /tmp/reef.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    cd "$work"
    mkdir -m 700 gnupg
    export GNUPGHOME="$work/gnupg"
    mkdir -p reef/partial debian/partial
    cat > reef.asc <<'REEF_KEY'
-----BEGIN PGP PUBLIC KEY BLOCK-----

mDMEavwcfBYJKwYBBAHaRw8BAQdAqiD1vZsBjbLqBb87vGNDQY7lT92XKrC2E6iX
kkvRQiu0NkN1dGVmaXNoIFJlZWYgQXJjaGl2ZSBTaWduaW5nIEtleSA8aGVsbG9A
Y3V0ZWZpc2gub3JnPoiQBBMWCgA4FiEELBEw9w+lXZMT1bH8IHmSPyJ60B4FAmr8
HHwCGwMFCwkIBwIGFQoJCAsCBBYCAwECHgECF4AACgkQIHmSPyJ60B4MigD8DsEj
iF0X2eDPY6INPEgFSBKkOB1My+Wq9xBRC1XJsLoA/RxBfg9MrQWsoblrOEeEwI84
cqsg4pWqw0RnhI6rOFYP
=jutL
-----END PGP PUBLIC KEY BLOCK-----
REEF_KEY
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-time 45 --max-filesize 1048576 \
        https://download.cutefish.org/debian/cutefish.asc -o debian.asc
    index() {
        cmd=$1
        shift
        "$cmd" -o Dir::Etc::SourceList="$work/$feed.list" -o Dir::Etc::SourceParts=- \
            -o Dir::State::Lists="$work/$feed" -o Dir::State::status=/dev/null \
            -o Dir::Cache::pkgcache="" -o Dir::Cache::srcpkgcache="" \
            -o Dir::Etc::preferences=/dev/null -o Dir::Etc::preferencesparts=- \
            -o Acquire::Languages=none -o Acquire::Retries=2 -o APT::Update::Error-Mode=any \
            -o Acquire::Check-Valid-Until=true -o Acquire::AllowInsecureRepositories=false \
            -o APT::Get::AllowUnauthenticated=false "$@"
    }
    reef_fetch() { index apt-get "$@"; }
    for feed in reef debian; do
        if [ "$feed" = reef ]; then pin=2C1130F70FA55D9313D5B1FC2079923F227AD01E
        else pin=5F527F0CB9764BA0AF99BAE5F4A430BC9E1091A7; fi
        gpg --batch --no-options --with-colons --show-keys "$feed.asc" > keys
        [ "$(awk -F: '$1=="pub" {p=1} $1=="fpr" && p {print $10;p=0}' keys)" = "$pin" ] || exit 100
        echo "deb [arch=arm64 signed-by=$work/$feed.asc,$pin] https://download.cutefish.org/$feed trixie-nightly main" > "$feed.list"
        index apt-get update
        grep -Fx 'Origin: Cutefish' "$feed"/*_InRelease
        grep -Fx 'Codename: trixie-nightly' "$feed"/*_InRelease
    done
    mkdir -p "$state"
    : > candidates
    set --
    for pkg in cutefish-reef cutefish-webkit cutefish-toolkit; do
        if [ "$pkg" = cutefish-reef ]; then feed=reef; else feed=debian; fi
        index apt-cache show "$pkg:arm64" > metadata
        version=$(awk '/^Version: / {print $2; exit}' metadata)
        dpkg --validate-version "$version"
        installed=$(dpkg-query -W -f='${db:Status-Status} ${Version}' "$pkg:arm64" 2>/dev/null || true)
        if [ "$installed" = "installed $version" ]; then continue; fi
        case "$installed" in
            "installed "*) old=${installed#installed }
                dpkg --compare-versions "$old" lt "$version" || continue
                if apt-mark showhold | grep -Fxq -e "$pkg" -e "$pkg:arm64"; then
                    echo "Keeping held package $pkg."
                    continue
                fi ;;
            *) old=- ;;
        esac
        printf '%s %s %s\n' "$pkg" "$old" "$version" >> candidates
        if [ "$mode" != check ]; then
            download_archives reef_fetch "$pkg"
            file=$(echo "$archive_dir/${pkg}_"*.deb)
            hash=$(awk '/^SHA256: / {print $2; exit}' metadata)
            actual=$(sha256sum -- "$file")
            [ "${actual%% *}" = "$hash" ] || exit 100
            [ -f "$file" ] && [ ! -L "$file" ] && [ "$(dpkg-deb -f "$file" Package)" = "$pkg" ] &&
              [ "$(dpkg-deb -f "$file" Architecture)" = arm64 ] && [ "$(dpkg-deb -f "$file" Version)" = "$version" ] || exit 100
            set -- "$@" "$file"
        fi
    done
    if [ "$mode" != check ]; then
        if [ "$#" -gt 0 ] || [ ! -x /usr/bin/7z ]; then
            apt-get -q check
            install_apt --no-install-recommends \
                -o Dpkg::Options::=--force-confold -o APT::Get::allow-downgrades=false \
                -o APT::Get::allow-change-held-packages=false "$@" 7zip
            apt-get -q check
        fi
        [ -x /usr/bin/reef ] || exit 100
        for pkg in cutefish-reef cutefish-webkit cutefish-toolkit; do
            [ "$(dpkg-query -W -f='${db:Status-Status} ${Architecture}' "$pkg:arm64")" = "installed arm64" ] || exit 100
            dpkg-query -W "$pkg:arm64"
        done
        touch "$state/managed"
        : > candidates
        echo "Verified ARM64 Reef, WebKit and Toolkit."
    fi
    stage=$(mktemp "$state/.versions.XXXXXXXX")
    cat candidates > "$stage"
    chmod 644 "$stage"
    mv -Tf "$stage" "$state/versions"
)

# Hangover publishes a tarball rather than an APT repository. The digest,
# length and exact component versions travel together in the signed APK.
# Never trust a release name, an unverified redirect or a cache hit alone.
windows_plan() {
    printf "'%s' %s %s SHA256:%s\n" "$url" "$archive" "$bytes" "$digest"
}

windows_fetch() {
    source="$work/$archive"
    if stage_apt_archives windows_plan; then source="/tmp/$archive"; fi
    valid_archive() {
        [ -f "$source" ] && [ ! -L "$source" ] &&
            [ "$(stat -c %s "$source")" = "$bytes" ] &&
            printf '%s  %s\n' "$digest" "$source" | sha256sum --check --status -
    }
    if ! valid_archive; then
        curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
            --max-time 1200 --max-filesize "$bytes" "$url" -o download || exit 101
        mv -Tf download "$source"
        valid_archive || { echo "Windows runtime archive verification failed." >&2; exit 100; }
    fi
}

# Wine's mscoree probes this exact version in the shared data directory.
# Use the ARM64 host distribution (also contains x86 and x64 CLR libraries).
# No third-party program runs in the package worker. Wine registers support
# inside the user's prefix on its first normal launch.
install_wine_mono() {
    bytes=42809104
    digest=227cbeef943c71d9bbcbd9d00ea026decbc4ecfb758346f13d2a34a7fd8ecfcf
    archive="wine-mono_${mono}_arm64.tar.xz"
    url="https://github.com/wine-mono/wine-mono/releases/download/wine-mono-$mono/wine-mono-$mono-arm64.tar.xz"
    windows_fetch
    python3 - "$source" "$mono_dir" <<'MONO'
from pathlib import Path
import os, shutil, sys, tarfile, tempfile

dest = Path(sys.argv[2])
os.umask(0o022)
dest.parent.mkdir(parents=True, exist_ok=True)
if dest.exists() or dest.is_symlink():
    sys.exit("Wine Mono directory is incomplete. Move it aside before retrying.")
with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".luminux-mono-") as stage:
    root = Path(stage) / dest.name
    remaining = 768 * 1024**2
    links = []
    regular = set()
    with tarfile.open(sys.argv[1], "r:xz") as payload:
        for count, member in enumerate(payload, 1):
            name = Path(member.name)
            if (count > 20000 or not name.parts or name.parts[0] != dest.name
                    or ".." in name.parts or len(member.name) > 1024):
                sys.exit(100)
            path = Path(stage) / name
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
                path.chmod(0o755)
            elif member.isfile() and not member.issparse() and 0 <= member.size <= remaining:
                remaining -= member.size
                path.parent.mkdir(parents=True, exist_ok=True)
                with payload.extractfile(member) as src, path.open("xb") as out:
                    shutil.copyfileobj(src, out, 1024**2)
                    os.fchmod(out.fileno(), 0o755 if member.mode & 0o111 else 0o644)
                regular.add(path)
            elif member.issym() and path != root and 0 < len(member.linkname) <= 1024:
                path.parent.mkdir(parents=True, exist_ok=True)
                links.append((path, member.linkname))
            else:
                sys.exit("Unexpected entry in Wine Mono archive.")
    # Mono publishes relative aliases from lib/mono/4.5 into its GAC.
    # Resolve every component while the tree contains no links. Accept
    # only direct references to regular files from this verified archive.
    for path, link in links:
        if Path(link).is_absolute() or link.endswith("/"):
            sys.exit(100)
        target = path.parent
        for part in Path(link).parts:
            if not target.is_dir() or (part == ".." and target == root):
                sys.exit(100)
            target = target.parent if part == ".." else target / part
        if target not in regular:
            sys.exit("Unexpected Wine Mono link target.")
    for path, link in links:
        path.symlink_to(link)
    for required in ("support/winemono-support.msi", "support/winemono-support.cab",
                     "bin/libmono-2.0-x86.dll", "bin/libmono-2.0-x86_64.dll", "bin/libmono-2.0-arm64.dll"):
        if not (root / required).is_file() or not (root / required).stat().st_size:
            sys.exit("Wine Mono is missing a runtime component.")
    os.rename(root, dest)
MONO
}

windows_sync() (
    set -eu
    mode=$1
    cache_base=${2:-5}
    state=/var/lib/luminux-windows
    if [ "$mode" != install ]; then
        [ -f "$state/managed" ] && [ -x /usr/bin/wine ] || exit 0
    fi
    [ "$(dpkg --print-architecture)" = arm64 ] || exit 100
    echo LUMINUX_STORE_WINDOWS
    release=12.0-rc3
    mono=11.3.0
    mono_dir=/usr/share/wine/mono/wine-mono-$mono
    need_mono=no
    for component in support/winemono-support.msi support/winemono-support.cab \
        bin/libmono-2.0-arm64.dll bin/libmono-2.0-x86.dll bin/libmono-2.0-x86_64.dll; do
        [ -s "$mono_dir/$component" ] || need_mono=yes
    done
    bytes=292311040
    digest=0dd5089160a469ed511f8ba9fa73399126247be03638429df5d4009ffae14940
    archive="hangover_${release}_arm64.tar"
    url="https://github.com/AndreRH/hangover/releases/download/hangover-$release/hangover_${release}_debian13_trixie_arm64.tar"
    work=$(mktemp -d /tmp/hangover.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    cd "$work"
    : > candidates
    apt-mark showhold > held
    set --
    blocked=no
    for pkg in hangover-wine hangover-libarm64ecfex hangover-libwow64fex hangover-wowbox64; do
        version=$release
        if [ "$pkg" = hangover-wine ]; then version="$release~trixie"; fi
        installed=$(dpkg-query -W -f='${db:Status-Status} ${Version}' "$pkg:arm64" 2>/dev/null || true)
        case "$installed" in
            "installed $version") continue ;;
            "installed "*) old=${installed#installed }
                if ! dpkg --compare-versions "$old" lt "$version"; then blocked=yes; fi ;;
            *) old=- ;;
        esac
        if grep -Fxq -e "$pkg" -e "$pkg:arm64" held; then blocked=yes; fi
        printf '%s %s %s\n' "$pkg" "$old" "$version" >> candidates
        set -- "$@" "${pkg}_${version}_arm64.deb"
    done
    # Keep the Wine and emulator builds together, even if only one of the
    # four packages was held. Never undo a manual upgrade to a newer build.
    if [ "$blocked" = yes ]; then
        echo "Leaving held or newer Hangover components in place."
        [ "$mode" != install ] || exit 100
        : > candidates
    elif [ "$mode" = check ]; then
        if [ "$need_mono" = yes ]; then printf 'wine-mono - %s\n' "$mono" >> candidates; fi
    else
        if [ "$#" -gt 0 ] || [ "$need_mono" = yes ] || [ ! -f "$state/desktop-v1" ]; then
            apt-get -q check
            python3 - "$#" <<'SPACE'
import shutil, sys
if shutil.disk_usage("/").free < (3 if int(sys.argv[1]) else 1) * 1024**3:
    sys.exit(102)
SPACE
            # Nested subshells cannot publish their cache counter. Reserve
            # 8-10 during setup or 6-8 in the Store for our three requests.
            if [ "$luminux_cache_round" -lt "$cache_base" ]; then luminux_cache_round=$cache_base; fi
        fi
        if [ "$#" -gt 0 ]; then
            windows_fetch
            # Read only the expected flat, regular Debian packages. No
            # links, upstream paths, nested archives or permissions restored.
            python3 - "$source" "$bytes" "$@" <<'HANGOVER'
import shutil, sys, tarfile
remaining = int(sys.argv[2])
wanted = set(sys.argv[3:])
with tarfile.open(sys.argv[1], "r:") as payload:
    for member in payload:
        name = member.name.removeprefix("./")
        if name not in wanted:
            continue
        if not member.isfile() or member.issparse() or not 0 < member.size <= remaining:
            sys.exit(100)
        remaining -= member.size
        with payload.extractfile(member) as source, open(name, "xb") as target:
            shutil.copyfileobj(source, target, 1024**2)
        wanted.remove(name)
if wanted:
    sys.exit(100)
HANGOVER
            for file do
                pkg=${file%%_*}
                version=${file#*_}
                version=${version%_arm64.deb}
                [ "$(dpkg-deb -f "$file" Package)" = "$pkg" ] &&
                  [ "$(dpkg-deb -f "$file" Version)" = "$version" ] &&
                  [ "$(dpkg-deb -f "$file" Architecture)" = arm64 ] || exit 100
            done
            set -- "$work"/*.deb
        fi
        # Also upgrade the original .exe-only preview when the Wine packages
        # are current. Bring in office font substitutes, MSI tools, database,
        # printing and media libraries without host daemons or a second Wine.
        if [ "$#" -gt 0 ] || [ ! -f "$state/desktop-v1" ]; then
            install_apt --no-install-recommends "$@" fonts-liberation \
                fonts-crosextra-carlito fonts-crosextra-caladea msitools cabextract \
                libcups2t64 libodbc2 gstreamer1.0-plugins-base \
                libgl1 libglu1-mesa libvulkan1 libxcomposite1 libxcursor1 libxi6 libxinerama1 \
                libxrender1 libxrandr2 libxfixes3 libxxf86vm1 libpulse0 libasound2-plugins \
                libwayland-client0 libwayland-cursor0 libwayland-egl1 libxkbcommon0
            apt-get -q check
        fi
        # Older installs could finish successfully despite udev failing to
        # publish its generated database. Repair that missing file on a
        # Windows Apps install/update, without reinstalling Wine or udev.
        if [ -f /tmp/luminux-apt.so ] && [ -x /usr/bin/systemd-hwdb ] &&
           [ -d /usr/lib/udev/hwdb.d ] && [ ! -e /usr/lib/udev/hwdb.bin ] &&
           [ ! -L /usr/lib/udev/hwdb.bin ]; then
            LD_PRELOAD=/tmp/luminux-apt.so /usr/bin/systemd-hwdb --usr update
        fi
        if [ "$need_mono" = yes ]; then install_wine_mono; fi
        [ -x /usr/bin/wine ] && [ -x /usr/bin/wineboot ] && [ -x /usr/bin/wineserver ] || exit 100
        while read -r pkg old version; do
            [ "$(dpkg-query -W -f='${db:Status-Status} ${Architecture} ${Version}' "$pkg:arm64")" = "installed arm64 $version" ] || exit 100
        done < candidates
        # Wine builds its CentralProcessor registry keys from this file.
        # FEX needs them even for simple console programs. Keep the host's
        # sysfs private and leave any existing guest topology untouched.
        python3 - <<'PY'
import os
from pathlib import Path
online = Path("/sys/devices/system/cpu/online")
if not online.is_file():
    online.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    count = max(1, min(os.cpu_count() or 1, 256))
    with online.open("x") as f:
        f.write(("0" if count == 1 else "0-%d" % (count-1)) + "\n")
        os.fchmod(f.fileno(), 0o644)
PY
        mkdir -p "$state"
        touch "$state/desktop-v1" "$state/managed"
        : > candidates
        echo "Verified Hangover $release (ARM64) with FEX for x86 and x64, Wine Mono $mono and desktop support."
    fi
    stage=$(mktemp "$state/.versions.XXXXXXXX")
    cat candidates > "$stage"
    chmod 644 "$stage"
    mv -Tf "$stage" "$state/versions"
)

# An independent PRoot worker owns this /tmp. A running desktop never gets
# a root socket, an APT lock override or access to the Android archive cache.
live_store() (
    [ "$#" = 1 ] || exit 64
    case "$1" in
        check|update|reef-update|windows-update|runtimes-update|debian-update|debian-reef-update|debian-windows-update|install-*) ;;
        *) exit 64 ;;
    esac
    grep -Eq '^ID=(debian|"debian")$' /etc/os-release &&
        grep -Eq '^VERSION_ID=(13|"13")$' /etc/os-release || exit 64
    [ -f /tmp/cutefish-store.py ] && [ -d /opt/luminux-cutefish/current/store ] || exit 64
    luminux_live=1
    export LC_ALL=C.UTF-8
    # Reject concurrent manual package work before requesting a network
    # refresh. APT and dpkg still take their own locks for every mutation.
    python3 - <<'PY'
import fcntl, os, shutil, sys
if shutil.disk_usage("/").free < 128 * 1024 * 1024:
    sys.exit(102)
for lock in ("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock",
             "/var/lib/apt/lists/lock", "/var/cache/apt/archives/lock"):
    try:
        fd = os.open(lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        continue
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        sys.exit(103)
    finally:
        os.close(fd)
PY
    case "$1" in
        check) store_refresh; reef_sync check; windows_sync check ;;
        install-luminux-coding-deps)
            # A fixed support set only. Publisher binaries are always fetched
            # separately by the desktop account, never by this package worker.
            store_refresh
            echo LUMINUX_STORE_INSTALL
            install_apt --no-install-recommends git ripgrep bubblewrap xdg-utils \
                libasound2t64 libatspi2.0-0t64 libgbm1 libgtk-3-0t64 libnotify4 \
                libnss3 libsecret-1-0 libuuid1 libxss1 libxtst6 libpipewire-0.3-0t64
            apt-get -q check
            # Keep the private chroot helper separate from the Debian package.
            runtime=/opt/luminux-cutefish/coding-runtime
            install -d -m 0755 "$runtime"
            helper=$(mktemp "$runtime/.bwrap.XXXXXXXX")
            install -m 0755 /tmp/bwrap "$helper"
            mv -Tf "$helper" "$runtime/bwrap"
            ;;
        install-cutefish-reef) store_refresh; reef_sync install ;;
        install-hangover-wine) store_refresh; windows_sync install ;;
        reef-update|windows-update|runtimes-update)
            requested=$1
            if ! { [ "$requested" != windows-update ] && [ -f /var/lib/luminux-reef/managed ] && [ -x /usr/bin/reef ]; } &&
               ! { [ "$requested" != reef-update ] && [ -f /var/lib/luminux-windows/managed ] && [ -x /usr/bin/wine ]; }; then
                exit 0
            fi
            store_refresh
            if [ "$requested" != reef-update ]; then windows_sync update; fi
            if [ "$requested" != windows-update ]; then reef_sync update; fi
            ;;
        install-*) install_store_package "${1#install-}" ;;
        update|debian-update|debian-reef-update|debian-windows-update)
            requested=$1
            store_refresh
            echo LUMINUX_STORE_UPGRADE
            apt-get -q check
            # Keep local configuration and holds. New dependencies are
            # allowed, removals and dist-upgrade are never requested.
            set -- -y --no-remove --no-install-recommends --with-new-pkgs upgrade
            if stage_apt_archives apt-get -o Dir::Cache::archives=/tmp/ "$@"; then
                set -- -o Dir::Cache::archives=/tmp/ -o APT::Keep-Downloaded-Packages=true "$@"
            fi
            apt-get -o Dpkg::Use-Pty=0 "$@"
            apt-get -q check
            case "$requested" in update|debian-windows-update) windows_sync update ;; esac
            case "$requested" in update|debian-reef-update) reef_sync update ;; esac
            ;;
    esac
    # The Store writes a complete SQLite database and atomically replaces
    # the old one so active readers can finish against their original index.
    echo LUMINUX_STORE_INDEX
    python3 /tmp/cutefish-store.py --refresh-index
)

# Only called after Cutefish's key and isolated archive have been selected.
nightly() {
    apt-get -o Dir::Etc::SourceList="$work/sources.list" -o Dir::Etc::SourceParts=- \
        -o Dir::State::Lists="$work/lists" -o Dir::Cache::pkgcache="" -o Dir::Cache::srcpkgcache="" \
        -o Acquire::Languages=none -o Acquire::Retries=2 -o APT::Update::Error-Mode=any "$@"
}

# apt-get download uses the current directory and may accept an existing
# file by size alone. Check even previously staged files against the current
# signed index. Never treat a URL or filename from the plan as a shell path.
nightly_hits_valid() {
    for package do
        for candidate in "/tmp/${package}_"*.deb; do
            [ ! -L "$candidate" ] || return 1
            [ -e "$candidate" ] || continue
            [ -f "$candidate" ] || return 1
            expected=$(awk -v name="${candidate##*/}" 'NF == 4 && $2 == name {print $4}' "$request.plan") || return 1
            actual=$(sha256sum -- "$candidate") || return 1
            [ "$expected" = "SHA256:${actual%% *}" ] || return 1
        done
    done
}

download_nightly() {
    download_archives nightly "$@"
}

download_archives() {
    fetcher=$1
    shift
    # Resolve in a clean directory so APT reports every requested SHA-256.
    # On timeout or an invalid hit, stay here, away from late Android writes.
    archive_dir=$work
    if stage_apt_archives "$fetcher" download "$@" && nightly_hits_valid "$@"; then
        archive_dir=/tmp
    fi
    (cd "$archive_dir" && "$fetcher" download "$@")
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
