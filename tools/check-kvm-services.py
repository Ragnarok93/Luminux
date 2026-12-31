# SPDX-License-Identifier: GPL-3.0-or-later
"""Check service dispatch in isolation. No live system packages or sockets."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

script = Path("app/src/main/assets/kvm_services.sh")
subprocess.run(["/bin/sh", "-n", script], check=True)
wrapper, body = script.read_text().split("<<'PY'\n")
assert "exec /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin" in wrapper
assert "/usr/bin/python3 -I -" in wrapper and "cd /\n" in wrapper
service = {"__name__": "services"}
exec(compile(body.removesuffix("PY\n"), script, "exec"), service)
validate = service["validate"]


def refuses(function, *args):
    try:
        function(*args)
    except ValueError:
        return
    raise AssertionError(f"Unexpected approval of {args!r}")


for invalid in ([], ["setup"], ["setup", "docker", "extra"], ["setup", "docker.io"],
                ["update", "-y"], ["snap", "install", "app", "--classic"],
                ["snap", "install", "a", "b"], ["snap", "refresh", "x"],
                ["fex", "setup", "anything"], ["fex", "run", "id"], ["fex", "status"]):
    refuses(validate, invalid)
for operation in ("install", "remove"):
    for name in ("", "app;id", "$HOME", "/tmp/app", "foo\nbar", "-x", "two names", "--", "a"*129):
        for target in ("snap", "fex"):
            refuses(validate, [target, operation, name])
    for name in ("a--b", "a-", "123", "foo_bar", "v1.0", "local.snap", "app/edge", "x"*41):
        refuses(validate, ["snap", operation, name])
    for name in ("a", "nano:arm64", "nano:amd64:amd64", "nano+", "nano-", "nano=1", "nano*"):
        refuses(validate, ["fex", operation, name])
    validate(["fex", operation, "libstdc++6:amd64"])
    validate(["snap", operation, "hello-world"])

with patch.object(service["os"], "geteuid", return_value=0), \
     patch.object(service["os"], "uname", return_value=SimpleNamespace(machine="aarch64")), \
     patch.object(service["pwd"], "getpwnam", return_value=SimpleNamespace(pw_uid=110001, pw_gid=110001)), \
     patch.object(Path, "is_file", return_value=True), patch.object(Path, "is_dir", return_value=True), \
     patch.object(Path, "read_text", return_value="luminux.system=1 luminux.uid=110001") as flags:
    assert service["guest_uid"]("110001") == 110001
    refuses(service["guest_uid"], "10000")
    flags.return_value = "luminux.uid=110001"
    refuses(service["guest_uid"], "110001")

# A valid request must never carry Home, shell overrides or dynamic library
# paths into the privileged process. Probe the exact fresh user environment.
with patch.object(service["os"], "getgrouplist", return_value=[110001]), \
     patch.object(subprocess, "run") as process:
    service["run"]("podman", "info", uid=110001)
    params = process.call_args.kwargs
    assert params["user"] == params["group"] == 110001 and params["extra_groups"] == [110001]
    assert params["env"]["XDG_DATA_HOME"] == "/var/lib/luminux/data"
    assert params["env"]["XDG_RUNTIME_DIR"] == "/run/user/110001"
    assert params["env"]["HOME"] == "/home/luminux"
    assert params.get("shell") is None

free = service["free_range"]
assert free([], [0, 110001], 110001) == "110002-175537"
assert free(["other:100000:65536"], [0, 11001], 11001) == "165536-231071"
assert free(["luminux:100000:65536"], [0, 11001], 11001) is None
refuses(free, ["luminux:100000:65536"], [0, 110001], 110001)
refuses(free, ["luminux:100000:65536", "other:160000:65536"], [0, 11001], 11001)
refuses(free, ["luminux:200000:1"], [0, 110001], 110001)

calls = []
def record(*args, uid=None, read=False):
    calls.append((args, uid))
    if args[:2] == ("podman", "info"):
        return json.dumps({"host": {"security": {"rootless": True}}})
    if args[:2] == ("podman", "unshare"):
        return "0 110001 1\n1 200000 65536"


def check(*args):
    calls.clear()
    validate(list(args))
    service["dispatch"](list(args), 110001)
    return [argv for argv, _ in calls]


service["run"] = record
info = {"confinement": "strict"}
service["snapd"] = lambda path: info
for name, dependencies in service["PACKAGES"].items():
    with patch.object(service["grp"], "getgrnam", return_value=SimpleNamespace(gr_gid=994)), \
         patch.object(service["os"], "getgrouplist", side_effect=[[110001], [110001, 994]]), \
         patch.object(Path, "exists", return_value=True), patch.object(Path, "read_text", return_value=""), \
         patch.object(service["pwd"], "getpwall", return_value=[SimpleNamespace(pw_uid=110001)]), \
         patch.object(service["grp"], "getgrall", return_value=[SimpleNamespace(gr_gid=110001)]):
        commands = check("setup", name)
    assert commands[0][-2:] == ("--error-on=any", "update")
    assert commands[1][-len(dependencies):] == dependencies and "--no-remove" in commands[1]
    assert "APT::Get::AllowUnauthenticated=false" in commands[1] and commands[2][-1] == "check"
    if name == "flatpak":
        assert all(uid == 110001 for args, uid in calls[3:])
        assert ("systemctl", "--user", "is-active", "xdg-desktop-portal.service") in commands
    elif name == "docker":
        assert ("systemctl", "is-active", "docker.service") in commands
        assert ("usermod", "--append", "--groups", "docker", "luminux") in commands
        assert calls[-1][1] == 110001
    elif name == "podman":
        assert all(uid == 110001 for args, uid in calls if args[0] == "podman")
        assert ("usermod", "--add-subuids", "110002-175537",
                "--add-subgids", "110002-175537", "luminux") in commands
    else:
        assert ("systemctl", "is-active", "snapd.service") in commands
assert "--no-remove" in check("update")[1]
for params in (["setup"], ["install", "hello"], ["remove", "hello:amd64"]):
    assert check("fex", *params) == [("/usr/local/sbin/kvm-fex", *params)]

snap = {"type": "app", "name": "hello-world", "confinement": "strict", "status": "active"}
service["snapd"] = lambda path: info if path == "system-info" else [snap]
for key, bad in (("type", "base"), ("confinement", "classic"), ("confinement", "devmode"),
                 ("devmode", True), ("name", "other")):
    with patch.dict(snap, {key: bad}):
        for operation in ("install", "remove"):
            refuses(check, "snap", operation, "hello-world")
            assert not any(args[0] == "snap" for args, uid in calls)
with patch.dict(info, confinement="partial"):
    refuses(check, "snap", "install", "hello-world")
    assert not any(args[0] == "snap" for args, uid in calls)
assert ("snap", "install", "--stable", "hello-world") in check("snap", "install", "hello-world")
with patch.dict(snap, status="inactive"):
    refuses(check, "snap", "install", "hello-world")
responses = iter([info, [snap], []])
service["snapd"] = lambda _: next(responses)
assert ("snap", "remove", "hello-world") in check("snap", "remove", "hello-world")
print("Guest service policy and mocked probes passed. Live installation requires the system guest.")
