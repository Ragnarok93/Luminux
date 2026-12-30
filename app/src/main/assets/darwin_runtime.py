#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Guest-side Mac app tools. Run only as the ordinary Linux desktop user."""
import argparse
import json
import os
from pathlib import Path
import re
import selectors
import socket
import stat
import struct
import subprocess
import sys
import time

from darwin_bundle import BundleError, inspect_bundle, validate

LOCAL = Path.home() / ".local/opt/luminux-darling/bin/darling"
SYSTEM = Path("/opt/darling/bin/darling")
DARLING = LOCAL if LOCAL.exists() or not SYSTEM.exists() else SYSTEM
PREFIX = Path.home() / ".luminux-darwin"
MAX_STATUS = 65536


class RuntimeUnavailable(Exception):
    pass


def environment():
    # Keep the session's display, sound and driver choices. Never inherit a
    # desktop toolkit's library path or a caller's Darling mode / prefix.
    keys = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "XDG_RUNTIME_DIR",
            "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
            "PULSE_SERVER", "PULSE_RUNTIME_PATH", "PIPEWIRE_REMOTE",
            "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "LIBGL_ALWAYS_SOFTWARE",
            "PROOT_LOADER", "PROOT_TMP_DIR")
    return dict({key: os.environ[key] for key in keys if key in os.environ},
                PATH="/usr/local/bin:/usr/bin:/bin", DARLING_NONROOT="1", DPREFIX=str(PREFIX))


def check_executable(path):
    try:
        mode = path.lstat().st_mode
    except OSError:
        raise RuntimeUnavailable("Darling is missing or incomplete in this Linux installation.") from None
    if (not stat.S_ISREG(mode) or mode & (stat.S_ISUID | stat.S_ISGID)
            or not os.access(path, os.X_OK)):
        raise RuntimeUnavailable("Darling needs ordinary executable files without setuid or setgid.")


def read_status(env):
    # Bound both elapsed time and output, including a process that never
    # closes stdout. Never put guest JSON, paths or stderr into diagnostics.
    deadline = time.monotonic() + 5
    data = bytearray()
    try:
        with subprocess.Popen([str(DARLING), "status", "--json"], env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as child:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise RuntimeUnavailable("Darling took too long to answer.")
                        block = os.read(child.stdout.fileno(), 8192)
                        if not block:
                            break
                        data.extend(block)
                        if len(data) > MAX_STATUS:
                            raise RuntimeUnavailable("Darling returned an oversized status report.")
                if child.wait(timeout=max(0, deadline - time.monotonic())):
                    raise RuntimeUnavailable("Darling could not report its status.")
            finally:
                if child.poll() is None:
                    child.kill()
        return json.loads(data)
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        raise RuntimeUnavailable("Could not read Darling status. Check the installed ARM64 runtime.") from None


def exited_server(pid):
    # Darling status uses kill(pid, 0), which also succeeds on a zombie.
    # Like Darling's findInitProcess, check the state after the last ')'.
    # Luminux's chroot PID 1 reaps exited processes every 200 ms.
    if type(pid) is not int or pid < 1:
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as info:
            return info.read(1024).rpartition(b") ")[2][:2] in (b"Z ", b"X ")
    except OSError:
        return False


def same_namespaces(proc):
    # Compare the kernel's namespace identifiers. PRoot can return the
    # correct magic link text but treats stat's target as a guest path.
    # Only a missing user namespace on the caller permits skipping one.
    for kind in ("mnt", "user"):
        try:
            current = os.readlink(f"/proc/self/ns/{kind}")
        except FileNotFoundError:
            if kind == "user":
                continue
            raise
        if (not re.fullmatch(kind + r":\[[0-9]+\]", current)
                or os.readlink(proc / "ns" / kind) != current):
            return False
    return True


def our_server(pid):
    # Darling schema 1 reports null for a user-owned server in the initial
    # namespace. Confirm the server identity and both namespaces locally.
    if type(pid) is not int or pid < 1:
        return False
    proc = Path("/proc") / str(pid)
    try:
        return (proc.stat().st_uid == os.getuid()
                and (proc / "exe").samefile(DARLING.with_name("darlingserver"))
                and same_namespaces(proc))
    except OSError:
        return False


def check_status(data):
    try:
        if type(data["schema"]) is not int or data["schema"] != 1:
            raise RuntimeUnavailable("Unsupported Darling status version.")
        mode, install = data["mode"], data["darling"]
        if (mode["privilege"] != "unprivileged" or mode["selected"] != "nonroot"
                or install["setuid"] is not False):
            raise RuntimeUnavailable("Darling must be running in unprivileged nonroot mode.")
        root = DARLING.parent.parent
        if install["install_prefix"] != str(root):
            raise RuntimeUnavailable("Darling resolved a different installation.")
        image = data["image"]
        if (image["exists"] is not True or image["path"] != str(root / "libexec/darling")
                or not isinstance(image["slices"], list) or "arm64" not in image["slices"]):
            raise RuntimeUnavailable("Darling needs a matching ARM64 Mach-O system image.")
        prefix = data["prefix"]
        if (prefix["path"] != str(PREFIX) or prefix["error"] is not None
                or prefix["fs_mode"]["selected"] != "copy"
                or prefix["state"] not in ("absent", "empty", "initialized")
                or (prefix["state"] != "absent" and
                    (prefix["owned_by_user"] is not True or prefix["writable"] is not True))):
            raise RuntimeUnavailable("The Luminux Darling prefix is unavailable. Its files were preserved.")
        server = data["container"]
        if server["running"] is True and exited_server(server["pid"]):
            return False
        if type(server["running"]) is not bool or (server["running"] and
                (server["mode"] not in ("nonroot", None) or not our_server(server["pid"]))):
            raise RuntimeUnavailable("Could not confirm the mode of the running Darling session.")
        return server["running"]
    except (KeyError, TypeError):
        raise RuntimeUnavailable("Darling returned an incomplete status report.") from None


def check_identity():
    if os.environ.get("LUMINUX_DARLING_PROOT") == "0":
        raise RuntimeUnavailable("Enable Experimental PRoot for Darling before starting the desktop. If already enabled, the Linux account could not be mapped.")
    if os.geteuid() == 0 or os.getuid() == 0:
        raise RuntimeUnavailable("Run Darling from the unprivileged Linux desktop.")
    # PRoot can report a simulated uid to getuid(). Darling rejects any
    # service request whose kernel credentials disagree with that uid.
    try:
        first, second = socket.socketpair()
        with first, second:
            peer = first.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII"))
            if struct.unpack("iII", peer)[1] != os.getuid():
                raise RuntimeUnavailable("Darling needs a matching desktop account. Use Reef or try another installation.")
    except OSError:
        raise RuntimeUnavailable("Could not verify Darling service credentials in this desktop.") from None


def probe(env):
    check_identity()
    if PREFIX.is_symlink() or (PREFIX.exists() and not PREFIX.is_dir()):
        raise RuntimeUnavailable("The Luminux Darling prefix must be a local directory.")
    check_executable(DARLING)
    facts = read_status(env)
    try:
        running = check_status(facts)
    except RuntimeUnavailable:
        # The status snapshot can race PID 1 reaping the server. A fresh
        # status must still pass the same ownership and mode checks.
        if not (isinstance(facts, dict) and isinstance(facts.get("container"), dict)
                and facts["container"].get("running") is True):
            raise
        time.sleep(0.25)
        running = check_status(read_status(env))
    check_executable(DARLING.with_name("darlingserver"))
    check_executable(DARLING.parent.parent / "libexec/darling/usr/libexec/darling/mldr")
    return running


def framework_report(path):
    required, weak = inspect_bundle(path)
    def group(names):
        return ", ".join(names) or "None listed"
    return ("Direct framework links in the ARM64 executable\n\nRequired\n" + group(required)
            + "\n\nWeakly linked\n" + group(weak)
            + "\n\nOther libraries can require additional frameworks. This does not verify compatibility.")


def launch_command(path):
    # Validate before invoking even the guest launcher. Never forward
    # extra arguments, URLs or documents. 'exec' bypasses Darling's shell.
    binary = path.absolute() / "Contents/MacOS" / validate(path)
    if not os.access(binary, os.X_OK):
        raise BundleError("The Mac executable does not have execute permission.")
    env = environment()
    probe(env)
    return [str(DARLING), "exec", str(binary)], env


def device_test():
    """Run only Luminux's own fixture. Never interrupt another Mac app."""
    env = environment()
    if probe(env):
        raise RuntimeUnavailable("A Darling session is active. End the desktop and reopen it before testing.")
    fixture = Path(__file__).resolve().with_name("ReefFixture.app")
    command, env = launch_command(fixture)
    def invoke(argv, seconds):
        try:
            return subprocess.run(argv, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=seconds).returncode
        except subprocess.TimeoutExpired:
            raise RuntimeUnavailable("Darling timed out. End the desktop session and try again.") from None
    try:
        for step in ("First launch", "Second launch"):
            result = invoke(command, 180)
            if result != 37:
                raise RuntimeUnavailable(f"{step} returned {result}. The ARM64 test expected 37.")
            if not probe(env):
                raise RuntimeUnavailable("The ARM64 test ran, but the Darling server stopped unexpectedly.")
    finally:
        if probe(env) and (invoke([str(DARLING), "shutdown"], 30) or probe(env)):
            raise RuntimeUnavailable("Darling did not stop cleanly. End the desktop session before retrying.")
    return "ARM64 test passed. Two launches returned 37 and Darling stopped cleanly."


def run(action, path=None):
    if action == "test":
        print(device_test())
        return 0
    if action == "inspect":
        print(framework_report(path))
        return 0
    if action == "launch":
        command, env = launch_command(path)
        return os.execve(command[0], command, env)
    env = environment()
    running = probe(env)
    if action == "check":
        print("Darling ARM64 image detected · nonroot · " +
              ("session running" if running else "session stopped"))
        return 0
    if action == "shutdown":
        if not running:
            return 0
        args = ["shutdown"]
    else:
        raise ValueError("Unknown Darwin action")
    # Replace this CLI process so exit codes and session teardown reach the
    # actual launcher. Darling handles prefix creation and first-start locking.
    os.execve(str(DARLING), [str(DARLING), *args], env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("test", help="Run the Luminux ARM64 fixture and stop the test session")
    actions.add_parser("check", help="Check an installed Darling without starting it")
    actions.add_parser("shutdown", help="Stop this desktop user's Luminux Darling session")
    for action in ("inspect", "launch"):
        actions.add_parser(action).add_argument("app", type=Path)
    args = parser.parse_args()
    try:
        return run(args.action, getattr(args, "app", None))
    except (BundleError, RuntimeUnavailable) as error:
        print(error, file=sys.stderr)
    except OSError:
        print("Could not start the selected Darwin action.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
