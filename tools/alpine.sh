# Applied only to catalog Alpine package tasks with a private /tmp bind.
set -eu
base=https://dl-cdn.alpinelinux.org/alpine/v3.24
stock=$(printf '%s/main\n%s/community' "$base" "$base")
if [ "$(sed '/^[[:space:]]*#/d; /^[[:space:]]*$/d' /etc/apk/repositories)" = "$stock" ] &&
   [ -z "$(find /etc/apk/repositories.d /lib/apk/repositories.d -name '*.list' 2>/dev/null)" ]; then
    wait_for_files() {
        elapsed=0
        previous=
        while [ ! -f "/tmp/$1.ready" ]; do
            if [ -f /tmp/failed ]; then
                cat /tmp/failed >&2
                return 1
            fi
            progress=$(cat /tmp/progress 2>/dev/null || :)
            if [ -n "$progress" ] && [ "$progress" != "$previous" ]; then
                echo "$progress"
                previous=$progress
                elapsed=0
            fi
            if [ "$elapsed" -gt 180 ]; then
                echo "Android download stalled. Check the connection and retry." >&2
                return 1
            fi
            sleep 1
            elapsed=$((elapsed+1))
        done
    }

    local_apk() {
        /sbin/apk --no-network --no-cache --repositories-file /tmp/repositories "$@"
    }
    echo "Downloading Alpine indexes over Android HTTPS…"
    touch /tmp/index.request
    wait_for_files index
    printf '/tmp/main\n/tmp/community\n' > /tmp/repositories
    local_apk update
    # apk-tools 3 uses the first eight hex digits of the full index URL's SHA-256.
    # Publish only after apk has verified both signatures.
    save_index() {
        repo=$1
        key=$(printf '%s/%s/aarch64/APKINDEX.tar.gz' "$base" "$repo" | sha256sum | cut -c1-8)
        dest=/var/cache/apk/APKINDEX.$key.tar.gz
        tmp=$(mktemp /var/cache/apk/.luminux.XXXXXX) || return 1
        if cp "/tmp/$repo/aarch64/APKINDEX.tar.gz" "$tmp" && mv -f "$tmp" "$dest"; then return 0; fi
        rm -f "$tmp"
        return 1
    }
    cached=no
    if mkdir -p /var/cache/apk && save_index main && save_index community; then
        cached=yes
    else
        echo "Cannot save the index cache. Packages can still install from this session." >&2
    fi
    apk() {
        case "$1" in
            update) [ "$cached" = yes ] ;;
            add)
                shift
                echo "Resolving Alpine dependencies…"
                # "status" is installed-only. Requesting it for new packages makes apk 3 exit 1.
                local_apk query --world --format json --fields name,repositories,download-url "$@" > /tmp/plan
                mv /tmp/plan /tmp/packages.request
                wait_for_files packages
                local_apk add "$@"
                ;;
            *) local_apk "$@" ;;
        esac
    }
else
    echo "Using customized Alpine repositories directly."
fi
