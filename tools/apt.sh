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

store_configure() {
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
// The session and the worker have different /tmp mounts. Notify only via
// a guest-owned stamp. Never run user code or read the home as guest root.
DPkg::Post-Invoke { "(set -C; : > /var/cache/luminux-menus.changed) 2>/dev/null || touch -ch /var/cache/luminux-menus.changed || true"; };
ARCH
}

store_refresh() {
    store_configure
    # The native worker performed this transaction's signed refresh. Never
    # retry it or change versions under an already downloaded archive.
    if [ "${luminux_phase:-}" = apply ]; then
        return 0
    elif [ "${luminux_live:-}" = 1 ]; then
        echo LUMINUX_STORE_REFRESH
        refresh_apt || exit 101
    else
        refresh_apt
    fi
}

# Only the unprivileged native chroot downloads. A separate PRoot process
# provides guest root to dpkg. Neither worker receives Android privileges.
# Use the same operation-private /tmp and the existing verified APT cache.
prepare_store_archives() {
    [ "$(id -u)" != 0 ] || exit 125
    apt-get -q check
    if stage_apt_archives apt-get -o Dir::Cache::archives=/tmp/ -y --no-remove install "$@"; then
        archives=/tmp
    else
        # Avoid late writes from an unavailable or slow cache.
        archives=/tmp/native-archives
        mkdir -m 700 "$archives"
    fi
    apt-get -o Dir::Cache::archives="$archives/" -o APT::Keep-Downloaded-Packages=true \
        --download-only -y --no-remove install "$@"
    printf '%s\n' "$requested:arm64=$version" > /tmp/luminux-prepared
}

apply_store_archives() {
    [ "$(cat /tmp/luminux-prepared)" = "$requested:arm64=$version" ] || exit 100
    archives=/tmp
    if [ -d /tmp/native-archives ]; then archives=/tmp/native-archives; fi
    # APT can reuse existing files by size alone. Ask the resolver for all
    # expected SHA-256 hashes using an empty archive directory. Recheck the
    # actual payload immediately before the one offline dpkg transaction.
    mkdir -m 700 /tmp/verify-archives
    apt-get -o Dir::Cache::archives=/tmp/verify-archives/ -o Acquire::ForceHash=SHA256 \
        --print-uris -y --no-remove install "$@" > /tmp/verify-archives/plan
    python3 -I - "$archives" <<'ARCHIVES'
from pathlib import Path
import hashlib, os, re, stat, sys
root = Path(sys.argv[1])
remaining = {p.name for p in root.glob("*.deb")}
for line in Path("/tmp/verify-archives/plan").read_text().splitlines():
    if not line.startswith("'"):
        continue
    record = re.fullmatch(r"'https?://[^'\s]+' ([a-z0-9][a-z0-9.+-]*_[A-Za-z0-9.+%~-]+_(?:arm64|all)\.deb) ([0-9]+) SHA256:([a-fA-F0-9]{64})", line)
    if not record or record[1] not in remaining:
        sys.exit(100)
    remaining.remove(record[1])
    fd = os.open(root / record[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as package:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size != int(record[2]) or \
                hashlib.file_digest(package, "sha256").hexdigest() != record[3].lower():
            sys.exit(100)
if remaining:
    sys.exit(100)
ARCHIVES
    apt-get -o Dpkg::Use-Pty=0 -o Dir::Cache::archives="$archives/" \
        -o APT::Keep-Downloaded-Packages=true --no-download -y --no-remove install "$@"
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
    case "${luminux_phase:-}" in
        prepare) prepare_store_archives --no-install-recommends "$@"; return ;;
        apply) apply_store_archives --no-install-recommends "$@" ;;
        '') install_apt --no-install-recommends "$@" ;;
        *) exit 64 ;;
    esac
    installed=$(dpkg-query -W -f='${db:Status-Status} ${Architecture} ${Version}' "$requested:arm64")
    if [ "$installed" != "installed arm64 $version" ]; then
        echo "Could not verify the installed ARM64 version of $requested." >&2
        exit 100
    fi
    echo "Verified $requested $version (ARM64)."
}

# Resolve an external feed in its own directory, without Debian's packages,
# other third-party sources, or the user's installed versions in the plan.
isolated_index() {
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

# Build a local package containing just the browser, desktop entry and icons.
# Do not run Brave's repo setup scripts, register jobs, install setuid helpers
# or modify the user's browser choice. APT still owns dependencies and files.
brave_package() {
    python3 - "$1" <<'BRAVE'
from email.parser import Parser
from pathlib import Path
import os, re, shutil, subprocess, sys, tarfile

root = Path("payload")
# Android cache directories propagate setgid to subdirectories even with
# umask 022. dpkg-deb rejects a 02755 DEBIAN directory. Set the mode on
# our new payload before creating children. The work directory stays private.
root.mkdir()
root.chmod(0o755)
for directory in ("DEBIAN", "usr/bin", "usr/share/applications"):
    (root / directory).mkdir(parents=True)
# The upstream brave-keyring package registers a persistent APT source.
# Our worker verifies that feed independently on each operation. Preserve
# all runtime dependencies and version constraints, excluding only that keyring.
info = Parser().parsestr(subprocess.check_output(["dpkg-deb", "-f", sys.argv[1]], text=True))
with (root / "DEBIAN/control").open("x") as control:
    for field in ("Package", "Version", "Architecture", "Maintainer", "Installed-Size", "Description"):
        if field in info:
            print(f"{field}: {info[field]}", file=control)
    for field in ("Pre-Depends", "Depends"):
        deps = [item.strip() for item in info.get(field, "").split(",")]
        deps = [item for item in deps if item and not re.fullmatch(r"brave-keyring\s*(\([^()]+\))?", item)]
        if deps:
            print(f"{field}: {', '.join(deps)}", file=control)
base = Path("opt/brave.com/brave")
budget = 768 * 1024**2
with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", sys.argv[1]], stdout=subprocess.PIPE) as proc:
    with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
        for entry in archive:
            path = Path(entry.name)
            if path.is_absolute() or ".." in path.parts:
                sys.exit(100)
            if not entry.isfile():
                continue
            if path.is_relative_to(base):
                if path.name == "chrome-sandbox" or "cron" in path.parts:
                    continue
            elif not (path.is_relative_to("usr/share/doc/brave-browser") or
                      re.fullmatch(r"usr/share/icons/hicolor/\d+x\d+/apps/brave-browser\.png", str(path))):
                continue
            if entry.issparse() or not 0 <= entry.size <= budget:
                sys.exit(100)
            budget -= entry.size
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as src, target.open("xb") as out:
                shutil.copyfileobj(src, out, 1024**2)
                os.fchmod(out.fileno(), 0o755 if entry.mode & 0o111 else 0o644)
    while proc.stdout.read(65536):
        pass
    if proc.wait():
        sys.exit(100)
with (root / base / "brave").open("rb") as exe:
    header = exe.read(20)
    if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\0":
        sys.exit(100)
for logo in (root / base).glob("product_logo_*.png"):
    size = logo.stem.split("_")[-1]
    if size.isdecimal():
        icon = root / f"usr/share/icons/hicolor/{size}x{size}/apps/brave-browser.png"
        icon.parent.mkdir(parents=True, exist_ok=True)
        if not icon.exists():
            shutil.copyfile(logo, icon)
BRAVE
    cat > payload/usr/bin/brave-browser <<'LAUNCH'
#!/bin/sh
[ "$(id -u)" != 0 ] || exit 64
launcher=/opt/luminux-cutefish/current/usr/bin/luminux-browser
if [ -x /tmp/luminux-browser ]; then launcher=/tmp/luminux-browser; fi
exec "$launcher" --browser=brave-browser "$@"
LAUNCH
    chmod 755 payload/usr/bin/brave-browser
    cat > payload/usr/share/applications/brave-browser.desktop <<'DESKTOP'
[Desktop Entry]
Name=Brave
Type=Application
Exec=/usr/bin/brave-browser %U
Icon=brave-browser
StartupWMClass=Brave-browser
Categories=Network;WebBrowser;
MimeType=text/html;x-scheme-handler/http;x-scheme-handler/https;
DESKTOP
    dpkg-deb --root-owner-group -Znone --build payload managed.deb
    rm -rf -- payload "$1"
}

brave_sync() (
    set -eu
    # The launcher, control file and icons need ordinary package permissions
    # even if the Android process uses a restrictive umask.
    umask 022
    mode=$1
    brave_step() {
        if [ "$mode" = install ]; then printf '\nLUMINUX_STORE_BRAVE_%s\n' "$1"; fi
    }
    state=/var/lib/luminux-brave
    installed=$(dpkg-query -W -f='${db:Status-Status} ${Version}' brave-browser:arm64 2>/dev/null || true)
    case "$installed" in
        "installed "*)
            # Don't replace a separately installed browser or run its maintainer scripts.
            [ -f "$state/managed" ] || exit 0
            old=${installed#installed }
            if apt-mark showhold | grep -Fxq -e brave-browser -e brave-browser:arm64; then
                : > "$state/versions"
                exit 0
            fi ;;
        *) [ "$mode" = install ] || exit 0; old=- ;;
    esac
    brave_step REPO
    work=$(mktemp -d /tmp/brave.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    cd "$work"
    feed=brave
    mkdir -p brave/partial
    # Brave Linux Release fingerprints published at https://brave.com/signing-keys/
    pins=DBF1A116C220B8C7164F98230686B78420038257,47D32A74E9A9E013A4B4926C68D513D36A73CD96,B2A3DCA350E67256740DF904DE4EC67BE4B0DCA0
    repo=https://brave-browser-apt-release.s3.brave.com
    unavailable() {
        echo "Could not verify or fetch Brave Stable. No browser changes were made." >&2
        # An unavailable optional feed must not break Debian updates or indexing.
        if [ "$mode" = install ]; then exit 101; fi
        exit 0
    }
    curl --proto '=https' -fsS --max-time 20 --max-filesize 1048576 \
        "$repo/brave-browser-archive-keyring.gpg" -o brave.gpg || unavailable
    echo "deb [arch=arm64 signed-by=$work/brave.gpg,$pins] $repo stable main" > brave.list
    isolated_index apt-get -o Acquire::https::Timeout=15 -o Acquire::Retries=1 update || unavailable
    isolated_index apt-cache --no-all-versions show brave-browser:arm64 > metadata || unavailable
    version=$(awk '/^Version: / {print $2; exit}' metadata)
    hash=$(awk '/^SHA256: / {print $2; exit}' metadata)
    dpkg --validate-version "$version" && [ "${#hash}" = 64 ] || unavailable
    : > candidates
    if [ "$old" = - ] || dpkg --compare-versions "$old" lt "$version"; then
        if [ "$mode" = check ]; then
            printf 'brave-browser %s %s\n' "$old" "$version" > candidates
        else
            python3 -c 'import shutil,sys; sys.exit(0 if shutil.disk_usage("/").free >= 2 * 1024**3 else 102)'
            brave_step DOWNLOAD
            isolated_index apt-get -o Acquire::https::Timeout=30 -o Acquire::Retries=1 \
                download "brave-browser:arm64=$version" || unavailable
            set -- "$work"/brave-browser_*_arm64.deb
            [ "$#" = 1 ] && [ -f "$1" ] && [ ! -L "$1" ] &&
                printf '%s  %s\n' "$hash" "$1" | sha256sum --check --status - &&
                [ "$(dpkg-deb -f "$1" Package)" = brave-browser ] &&
                [ "$(dpkg-deb -f "$1" Architecture)" = arm64 ] &&
                [ "$(dpkg-deb -f "$1" Version)" = "$version" ] || unavailable
            brave_step PACKAGE
            brave_package "$1"
            brave_step INSTALL
            # This transaction contains a local archive. Keep it out of
            # Android's HTTP-only package cache and let APT fetch dependencies.
            LUMINUX_APT_CACHE=0
            install_apt --no-install-recommends "$work/managed.deb"
            brave_step VERIFY
            apt-get -q check
            [ "$(dpkg-query -W -f='${db:Status-Status} ${Version}' brave-browser:arm64)" = "installed $version" ] &&
                [ -x /opt/brave.com/brave/brave ] && [ -x /usr/bin/brave-browser ] || exit 100
            mkdir -p "$state"
            touch "$state/managed"
            echo "Verified Brave Stable $version (ARM64)."
        fi
    fi
    stage=$(mktemp "$state/.versions.XXXXXXXX")
    cat candidates > "$stage"
    chmod 644 "$stage"
    mv -Tf "$stage" "$state/versions"
)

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
    reef_fetch() { isolated_index apt-get "$@"; }
    for feed in reef debian; do
        if [ "$feed" = reef ]; then pin=2C1130F70FA55D9313D5B1FC2079923F227AD01E
        else pin=5F527F0CB9764BA0AF99BAE5F4A430BC9E1091A7; fi
        gpg --batch --no-options --with-colons --show-keys "$feed.asc" > keys
        [ "$(awk -F: '$1=="pub" {p=1} $1=="fpr" && p {print $10;p=0}' keys)" = "$pin" ] || exit 100
        echo "deb [arch=arm64 signed-by=$work/$feed.asc,$pin] https://download.cutefish.org/$feed trixie-nightly main" > "$feed.list"
        isolated_index apt-get update
        grep -Fx 'Origin: Cutefish' "$feed"/*_InRelease
        grep -Fx 'Codename: trixie-nightly' "$feed"/*_InRelease
    done
    mkdir -p "$state"
    : > candidates
    set --
    for pkg in cutefish-reef cutefish-webkit cutefish-toolkit; do
        if [ "$pkg" = cutefish-reef ]; then feed=reef; else feed=debian; fi
        isolated_index apt-cache show "$pkg:arm64" > metadata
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

artcraft_user_source() {
    grep -qsiE 'getartcraft\.com(:443|:80)?/apt(/|[[:space:]"]|$)' /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources
}

# Upstream's postinst may have enrolled a previous editor. Reuse only its
# exact, enabled stanza and single-key keyring. A user-edited, disabled or
# redirected source opts out of independent discovery.
artcraft_default_source() {
    keyring=/etc/apt/keyrings/artcraft.gpg
    [ -f "$keyring" ] && [ ! -L "$keyring" ] || return 1
    hash=$(sha256sum < "$keyring") || return 1
    [ "${hash%% *}" = 3d223e4f96813bbdfd27d0673bab9edbc884473bb2e5929c662c48b2d5d5f72d ] || return 1
    for file in /etc/apt/sources.list.d/artcraft.sources /etc/apt/sources.list.d/artcraft-stable.sources; do
        [ -f "$file" ] && [ ! -L "$file" ] || continue
        if cmp -s "$file" - <<'SOURCE'
Types: deb
URIs: https://getartcraft.com/apt
Suites: stable
Components: main
Architectures: amd64 arm64 riscv64
Signed-By: /etc/apt/keyrings/artcraft.gpg
SOURCE
        then
            printf '%s\n' "$file"
            return 0
        fi
    done
    return 1
}

# The signed APK supplies the minimum release in this worker's private /tmp.
# Only a fixed release key crosses from the desktop. APT owns the original
# package, dependencies, launcher, MIME associations and future removal.
artcraft_install() (
    python3 -I /tmp/artcraft.py fresh "$1" || exit "$?"
    work=$(mktemp -d /tmp/artcraft.XXXXXXXX)
    trap 'rm -rf "$work"' EXIT
    cd "$work"
    store_refresh
    # Use the publisher's signed ARM64 index only for newer releases. Keep
    # the APK digest as an offline metadata fallback. Never trust a partial
    # stanza from a failed refresh, or bypass a configured publisher source.
    : > metadata
    if artcraft_user_source; then
        if list=$(artcraft_default_source); then
            apt-cache -o Dir::Etc::SourceList="$list" -o Dir::Etc::SourceParts=- \
                -o Dir::Cache::pkgcache="" -o Dir::Cache::srcpkgcache="" \
                --no-all-versions show "$1:arm64" > candidate && mv candidate metadata
        fi
    else
        if artcraft_index && isolated_index apt-cache -o Dir::Etc::preferences=/etc/apt/preferences \
            -o Dir::Etc::preferencesparts=/etc/apt/preferences.d --no-all-versions show "$1:arm64" > candidate; then
            mv candidate metadata
        else
            echo "ArtCraft release check unavailable. Using the signed APK catalog." >&2
        fi
    fi
    python3 -I /tmp/artcraft.py download "$1" "$work/app.deb" "$work/metadata"
    # A configured publisher source can make APT prefer its own copy of
    # this exact package, even with a local path. Supply the authenticated
    # bytes in this transaction's private archive cache under APT's name.
    version=$(dpkg-deb -f "$work/app.deb" Version)
    archive="$work/archives/${1}_${version}_arm64.deb"
    mkdir -p "$work/archives/partial"
    mv "$work/app.deb" "$archive"
    echo LUMINUX_STORE_INSTALL
    LUMINUX_APT_CACHE=0
    # rfd uses our Files portal over libdbus and runs GTK Zenity for
    # messages and as the fallback picker. The .deb omits these helpers.
    install_apt -o Dir::Cache::archives="$work/archives/" --no-install-recommends "$archive" libdbus-1-3 zenity
    apt-get -q check
    python3 -I /tmp/artcraft.py verify "$1" "$work/metadata"
)

# ArtCraft Linux Release Signing Key. Public trust anchor from
# storytold/craft-common-actions@8a18c5ca6d20efd2a65ce4fbf943b3a7e62f06fa
# scripts/linux-postinst.sh. Use only for a disposable, isolated ARM64 list.
artcraft_index() {
    mkdir -p artcraft/partial
    cat > artcraft.asc <<'ARTCRAFT_KEY'
-----BEGIN PGP PUBLIC KEY BLOCK-----

xjMEaulK1xYJKwYBBAHaRw8BAQdAqHJeDCjY6Hx5FTn/hW+aqu6V394ubLk0
Zj3CbftDwFnNIkFydENyYWZ0IExpbnV4IFJlbGVhc2UgU2lnbmluZyBLZXnC
kwQTFgoAOxYhBCt2dBtBSq1s0z5jEhOgBcC518PtBQJq6UrXAhsBBQsJCAcC
AiICBhUKCQgLAgQWAgMBAh4HAheAAAoJEBOgBcC518PtGeUA/RjvULBTLlcc
c+2wtJkfjSnCV+cfPUMEGmW7XkZWkk51AP9w2A/WLv+79nREWEpZzI8LGK5E
jrNazP+sY0l7j5rFCM4zBGrpStcWCSsGAQQB2kcPAQEHQPl7XkQ1gWsvSPf/
T9b4m/UHcjJjBpSOtpYlWR56er5RwsAvBBgWCgAgFiEEK3Z0G0FKrWzTPmMS
E6AFwLnXw+0FAmrpStcCGwIAgQkQE6AFwLnXw+12IAQZFgoAHRYhBFaNwfaP
j67MeX88ewBtr2uw7zNOBQJq6UrXAAoJEABtr2uw7zNO7WkBAOHdlRZCkSD9
IPU6xPOiqZ7lz2qfiyqntLXyMaXX/WMSAP9FqPR/4hvJx/vp8QtPO6dxxNEv
tFKL8apIVyS0q/AeCQzqAP4i0aak3WJpOn1VzMjyaEpDlbsGSBkulYAXUkD9
Htj9mAD+NS+TqEr8HUCBt/7jazPonqqWHjOfe/4QixbOQIGv6gg=
=77LD
-----END PGP PUBLIC KEY BLOCK-----
ARTCRAFT_KEY
    feed=artcraft
    pin=2B76741B414AAD6CD33E631213A005C0B9D7C3ED
    echo "deb [arch=arm64 signed-by=$work/artcraft.asc,$pin] https://getartcraft.com/apt stable main" > artcraft.list
    isolated_index apt-get -o Acquire::https::Timeout=20 -o Acquire::Retries=1 update
}

# Never add a machine-wide source. An existing publisher entry (even a
# disabled one) leaves policy to the user's APT configuration. Only inspect
# named, already installed ARM64 desktop apps and keep local imports separate.
artcraft_sync() (
    state=/var/lib/luminux-artcraft
    [ -f /tmp/artcraft.py ] || exit 0
    if artcraft_user_source; then
        rm -f "$state/versions" "$state/unavailable"
        exit 0
    fi
    names=$(python3 -I /tmp/artcraft.py installed)
    if [ -z "$names" ]; then
        rm -f "$state/versions" "$state/unavailable"
        exit 0
    fi
    mode=$1
    umask 022
    work=$(mktemp -d /tmp/artcraft.XXXXXXXX)
    trap 'rm -rf "$work"' EXIT
    cd "$work"
    mkdir -p "$state"
    if ! artcraft_index; then
        echo "ArtCraft update check unavailable." >&2
        rm -f "$state/versions"
        touch "$state/unavailable"
        exit 0
    fi
    rm -f "$state/unavailable"
    : > candidates
    LUMINUX_APT_CACHE=0
    for pkg in $names; do
        old=$(dpkg-query -W -f='${Version}' "$pkg:arm64")
        isolated_index apt-cache --no-all-versions show "$pkg:arm64" > metadata || continue
        version=$(awk '/^Version: / {print $2; exit}' metadata)
        hash=$(awk '/^SHA256: / {print $2; exit}' metadata)
        [ "${#hash}" = 64 ] && dpkg --validate-version "$version" &&
            dpkg --compare-versions "$old" lt "$version" || continue
        if [ "$mode" = check ]; then
            printf '%s %s %s\n' "$pkg" "$old" "$version" >> candidates
            continue
        fi
        isolated_index apt-get download "$pkg:arm64=$version"
        set -- "$work"/*.deb
        [ "$#" = 1 ] && [ -f "$1" ] && [ ! -L "$1" ] || exit 106
        actual=$(sha256sum < "$1")
        [ "${actual%% *}" = "$hash" ] &&
            [ "$(dpkg-deb --show --showformat='${Package} ${Architecture} ${Version}' "$1")" = "$pkg arm64 $version" ] || exit 106
        install_apt --no-install-recommends "$1" libdbus-1-3 zenity
        rm -f "$1"
        [ "$(dpkg-query -W -f='${db:Status-Status} ${Architecture} ${Version}' "$pkg:arm64")" = "installed arm64 $version" ] || exit 100
        apt-get -q check
    done
    stage=$(mktemp "$state/.versions.XXXXXXXX")
    cat candidates > "$stage"
    chmod 644 "$stage"
    mv -Tf "$stage" "$state/versions"
)

# Independent package workers own this /tmp. A running desktop never gets
# a root socket, an APT lock override or access to the Android archive cache.
debfile_install() (
    work=$(mktemp -d /tmp/debfile.XXXXXXXX)
    trap 'rm -rf "$work"' EXIT
    LUMINUX_APT_CACHE=0
    python3 -I /tmp/deb_installer.py stage "$1" "$work/app.deb"
    store_configure
    # Self-contained packages need no network. Refresh only before a
    # dependency download or if the local lists cannot resolve the plan.
    if ! apt-get -s --no-remove --no-install-recommends install "$work/app.deb" > "$work/plan" ||
       [ "$(grep -c '^Inst ' "$work/plan")" -gt 1 ]; then
        echo LUMINUX_STORE_REFRESH
        refresh_apt || exit 101
    fi
    echo LUMINUX_STORE_INSTALL
    install_apt --no-install-recommends "$work/app.deb"
    apt-get -q check
    python3 -I /tmp/deb_installer.py verify "$1" "$work/app.deb"
)

live_store() (
    [ "$#" = 1 ] || exit 64
    # Native preparation is limited to checks and regular catalog binaries.
    # Managed runtimes and scheduled updates keep their own PRoot paths.
    case "${luminux_phase:-}" in
        prepare|apply)
            case "$1" in
                install-debfile-*|install-artcraft-*|install-brave-browser|install-luminux-kvm|install-luminux-coding-deps|install-cutefish-reef|install-hangover-wine) exit 64 ;;
                install-*) ;;
                *) exit 64 ;;
            esac ;;
        '') ;;
        *) exit 64 ;;
    esac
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
        check) store_refresh; reef_sync check; windows_sync check; brave_sync check; artcraft_sync check ;;
        install-brave-browser) store_refresh; echo LUMINUX_STORE_INSTALL; brave_sync install ;;
        install-artcraft-*) artcraft_install "${1#install-artcraft-}" ;;
        install-debfile-*) debfile_install "${1#install-debfile-}" ;;
        install-luminux-kvm)
            python3 -c 'import shutil,sys;sys.exit(102 if shutil.disk_usage("/opt").free < 5*1024**3 else 0)'
            store_refresh
            echo LUMINUX_STORE_INSTALL
            install_apt --no-install-recommends qemu-system-arm squashfs-tools kmod cpio xz-utils zstd \
                python3-gi gir1.2-gtk-vnc-2.0 gir1.2-gtk-3.0 ca-certificates \
                e2fsprogs qemu-system-modules-opengl libegl1 libgl1-mesa-dri waypipe waffle-utils libgl1
            apt-get -q check
            python3 -I /tmp/kvm_image.py
            ;;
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
            brave_sync update
            artcraft_sync update
            ;;
    esac
    if [ "${luminux_phase:-}" = prepare ]; then exit 0; fi
    # The Store writes a complete SQLite database and atomically replaces
    # the old one so active readers can finish against their original index.
    echo LUMINUX_STORE_INDEX
    case "$1" in
        install-debfile-*)
            # A verified offline dpkg installation remains installed even
            # when there are no APT lists from which to rebuild the index.
            python3 /tmp/cutefish-store.py --refresh-index || echo "Refresh the Store index when online." >&2 ;;
        *) python3 /tmp/cutefish-store.py --refresh-index ;;
    esac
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

if [ "${luminux_phase:-}" != prepare ] && [ -f /tmp/luminux-apt.so ]; then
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
