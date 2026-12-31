# SPDX-License-Identifier: GPL-3.0-or-later
# Executed only in the disposable CI image as its ordinary desktop user.
if ip route get 10.0.2.2 >/dev/null 2>&1; then exit 1; fi
curl -fsS --retry 2 --max-time 15 https://deb.debian.org/debian/README -o /dev/null
echo LUMINUX_GUEST_HTTPS
if [ -x /opt/app/codex ]; then
    /opt/app/codex --version
    /opt/app/codex sandbox -- /bin/pwd
    echo LUMINUX_GUEST_CODEX_SANDBOX
else
    test -x /opt/app/ChatGPT
    if command -v ldd >/dev/null && ldd /opt/app/ChatGPT | grep 'not found'; then exit 1; fi
fi

# Simulate the final GET a browser makes after a successful authorization.
# The test opens this port separately in the guest and in the chroot.
(
    if [ -x /opt/app/ChatGPT ]; then
        # Only acknowledge after a visible Electron window has persisted.
        timeout 140 xdotool search --sync --onlyvisible --class 'ChatGPT|Codex' >/dev/null
        sleep 3
        xdotool search --onlyvisible --class 'ChatGPT|Codex' >/dev/null
        echo LUMINUX_GUEST_CHATGPT_WINDOW
    fi
    curl -fs --retry 90 --retry-delay 2 --retry-connrefused --max-time 15 \
        'http://127.0.0.1:48423/auth/callback?code=synthetic&state=ci-test' -o /dev/null
) &
