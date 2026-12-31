# SPDX-License-Identifier: GPL-3.0-or-later
# Executed only in the disposable CI image as its ordinary desktop user.
if ip route get 10.0.2.2 >/dev/null 2>&1; then exit 1; fi
curl -fsS --retry 2 --max-time 15 https://deb.debian.org/debian/README -o /dev/null
echo LUMINUX_GUEST_HTTPS
/opt/app/codex --version
/opt/app/codex sandbox -- /bin/pwd
echo LUMINUX_GUEST_CODEX_SANDBOX

# Simulate the final GET a browser makes after a successful authorization.
# The test opens this port separately in the guest and in the chroot.
(
    curl -fs --retry 90 --retry-delay 2 --retry-connrefused --max-time 15 \
        'http://127.0.0.1:48423/auth/callback?code=synthetic&state=ci-test' -o /dev/null
) &
