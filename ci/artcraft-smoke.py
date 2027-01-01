#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check publisher launchers as the desktop user on Xvfb or native Wayland."""
import argparse
import ctypes
import os
from pathlib import Path
import signal
import subprocess
import time

from Xlib import X, Xatom, display, error


APPS = ("photocraft", "vectorcraft", "filmcraft", "lightcraft", "effectcraft",
        "designcraft", "pdfcraft", "anicraft", "texturecraft", "materialcraft")


def running():
    # gio exits before the application. As a Linux subreaper we own its
    # descendants, even after the intermediate launcher exits.
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
        return True
    except ChildProcessError:
        return False


def stop(group):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not running():
            return
        try:
            os.killpg(group, sig)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if not running():
                return
            time.sleep(0.1)
    raise SystemExit(f"FAIL: could not reap all children of launcher {group}")


def visible_window(screen, pid_atom, group, slug):
    for window in screen.root.query_tree().children:
        try:
            if window.get_attributes().map_state != X.IsViewable:
                continue
            owner = window.get_full_property(pid_atom, Xatom.CARDINAL)
            if not owner or not owner.value:
                continue
            pid = owner.value[0]
            if os.getpgid(pid) != group or not Path(f"/proc/{pid}/exe").samefile("/usr/bin/" + slug):
                continue
            geom = window.get_geometry()
            if geom.width < 480 or geom.height < 300 or window.get_wm_transient_for():
                continue
            return window.id, pid, geom.width, geom.height
        except (error.BadWindow, error.BadDrawable, FileNotFoundError, ProcessLookupError):
            continue  # A transient window can disappear during inspection.
    return None


def smoke(screen, pid_atom, slug):
    info = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${db:Status-Status} ${Architecture} ${Version}", slug],
        text=True, timeout=10)
    if not info.startswith("installed arm64 "):
        raise RuntimeError(f"expected installed arm64 package, got {info!r}")
    desktop = Path(f"/usr/share/applications/ai.storyteller.{slug}.desktop")
    # MaterialCraft 0.5.0 advertises its display name as the Wayland ID.
    # Cutefish folds case when matching StartupWMClass, wlrctl does not.
    wayland_id = "MaterialCraft" if slug == "materialcraft" else desktop.stem
    print(f"START {slug} {info} via {desktop.name}", flush=True)
    status = Path("/tmp/artcraft.status")
    status.unlink(missing_ok=True)
    preview = Path("/tmp/filmcraft.status")
    preview.unlink(missing_ok=True)
    started = time.monotonic()
    launcher = subprocess.Popen(["/usr/bin/gio", "launch", desktop], start_new_session=True)
    try:
        if launcher.wait(timeout=10):
            raise RuntimeError(f"gio exited with {launcher.returncode}")
        previous = None
        while time.monotonic() - started < 60:
            if not running():
                raise RuntimeError("application exited before a stable window appeared")
            if screen is None:
                mapped = subprocess.run(["wlrctl", "toplevel", "find", "app_id:" + wayland_id], timeout=5)
                window = wayland_id if mapped.returncode == 0 else None
            else:
                window = visible_window(screen, pid_atom, launcher.pid, slug)
            if window != previous:
                previous, since = window, time.monotonic()
            if window and time.monotonic() - since >= 3:
                # Xvfb and labwc do not send the native Cutefish map signal.
                # This independently observed window must have used our adapter.
                if not status.is_file() or status.read_text() != f"{slug} software starting 0 none\n":
                    raise RuntimeError("the desktop command bypassed the session adapter")
                if slug == "filmcraft" and info.endswith(" 0.21.1-1"):
                    # The release build detects the actual software adapter in
                    # this guest. Require a separate live preview diagnosis.
                    assert preview.read_bytes() == b"software\n"
                    print("Verified FilmCraft CPU preview diagnosis on a live window", flush=True)
                if screen is None:
                    return f"mapped Wayland window {window} after {since - started:.1f}s"
                _, pid, width, height = window
                return f"visible X11 window {width}x{height} pid={pid} after {since - started:.1f}s"
            time.sleep(0.25)
        raise RuntimeError("no stable, visible application window within 60s")
    finally:
        if launcher.poll() is None:
            launcher.kill()
            launcher.wait()
        stop(launcher.pid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wayland", action="store_true")
    parser.add_argument("apps", nargs="*", metavar="SLUG", help="default: all ten ArtCraft apps")
    args = parser.parse_args()
    apps = args.apps or APPS
    if set(apps) - set(APPS):
        parser.error(f"expected package names from {APPS}")
    if not os.geteuid() or os.uname().machine != "aarch64":
        raise SystemExit("BLOCKED: run as an unprivileged user on Linux ARM64")
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
        raise SystemExit("BLOCKED: cannot supervise detached desktop applications")
    connection = screen = pid_atom = None
    if args.wayland:
        os.environ.pop("DISPLAY", None)
    else:
        os.environ.pop("WAYLAND_DISPLAY", None)
        connection = display.Display()
        screen = connection.screen()
        pid_atom = connection.intern_atom("_NET_WM_PID")
    failures = []
    for slug in apps:
        try:
            result = smoke(screen, pid_atom, slug)
            print(f"PASS {slug} {result}", flush=True)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            failures.append(slug)
            print(f"FAIL {slug} {exc}", flush=True)
    if connection is not None:
        connection.close()
    if failures:
        raise SystemExit("Failed ArtCraft launches: " + ", ".join(failures))


if __name__ == "__main__":
    main()
