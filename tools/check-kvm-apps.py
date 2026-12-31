#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dashboard command boundaries and real Tk interaction in the CI guest fixture."""
import os
from pathlib import Path
import queue
import runpy
import subprocess as sp
import tempfile
from unittest.mock import patch

assets = Path(__file__).resolve().parent
if not (assets / "kvm_apps.py").exists():
    assets = assets.parent / "app/src/main/assets"
apps = runpy.run_path(str(assets / "kvm_apps.py"))
plan, installed = apps["plan"], apps["installed"]
admin = ["/usr/bin/sudo", "-n", "/usr/local/sbin/luminux-services"]
setup, remote = plan("flatpak", "setup")
assert setup == [*admin, "setup", "flatpak"]
assert remote == ["/usr/bin/flatpak", "remote-add", "--user", "--if-not-exists",
                  "flathub", "https://dl.flathub.org/repo/flathub.flatpakrepo"]
for tool, (_, _, example, _) in apps["TOOLS"].items():
    assert plan(tool, "update") == [[*admin, "update"]]
    for action in ("run", "install", "remove"):
        cmd, = plan(tool, action, example)
        assert cmd[-1] == example and cmd[0].startswith("/")
        if action != "run" and tool in ("snap", "fex"):
            assert cmd == [*admin, tool, action, example]
        else:
            assert "/usr/bin/sudo" not in cmd
        if tool == "flatpak":
            assert "--user" in cmd
        if tool in ("docker", "podman") and action == "run":
            assert "--rm" in cmd and "--pull=never" in cmd
            assert not {"-v", "--privileged", "--mount"} & set(cmd)
        for bad in ("", "extra arg", "--classic", "-h", "../bin/x", "foo;id", "foo\nbar", "a" * 270):
            try:
                plan(tool, action, bad)
            except ValueError:
                pass
            else:
                raise AssertionError((tool, action, bad))
assert plan("fex", "run", "hello") == [["/usr/local/sbin/kvm-fex", "run", "hello"]]
assert plan("fex", "install", "hello:amd64") == [[*admin, "fex", "install", "hello:amd64"]]
assert not apps["valid"]("fex", "hello-", "install")
assert not apps["valid"]("snap", "99", "install")
assert not apps["valid"]("snap", "bad--app", "install")
assert not apps["valid"]("podman", "unqualified", "install")
assert not apps["valid"]("flatpak", "name/sub", "install")
assert installed("fex", "libc6 2.38\nhello 1.0\n") == ["hello", "libc6"]
assert installed("docker", "alpine:latest\nacme/app:1\n<none>:<none>") == [
    "docker.io/acme/app:1", "docker.io/library/alpine:latest"]
rows = "Name Version Rev Tracking Publisher Notes\n" + "".join(
    f"app{i} 0.1 15 latest/stable dev {state}\n"
    for i, state in enumerate(["-", "classic", "devmode", "disabled", "jailmode", "dangerous", "base"]))
assert installed("snap", rows) == ["app0"]
assert "root" in apps["warning"]("docker", "setup", "")
with patch.object(sp, "check_output", side_effect=["strict", rows, "strict", rows, "partial"]):
    apps["check_access"]("snap", "run", "app0")
    for name in ("app1", "app0"):
        try:
            apps["check_access"]("snap", "run", name)
        except ValueError:
            pass
        else:
            raise AssertionError("Non-strict snapshot was allowed")
with patch.object(sp, "Popen", side_effect=FileNotFoundError()) as launch:
    events = queue.Queue()
    apps["operate"](events, "flatpak", "setup", "", [setup, remote])
    assert launch.call_count == 1 and events.get_nowait()[0] == "error"
print("Verified command plans, input restrictions, user Flathub remote and privilege prompts")

if os.getenv("DISPLAY"):
    import tkinter as tk
    from tkinter import messagebox
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
        (Path(folder) / "luminux-graphics").write_text("Wayland unavailable | VNC software (llvmpipe)\n")
        root = tk.Tk()
        ui = apps["Dashboard"](root)
        root.update()
        assert ui.tool == "flatpak" and root.winfo_width() <= 1280 and root.winfo_height() <= 720
        for key in apps["TOOLS"]:
            ui.tabs[key].invoke()
            root.update()
            assert ui.tool == key and ui.entry.winfo_ismapped()
            assert ui.install.winfo_rooty() < ui.log.winfo_rooty() and ui.log.winfo_height() > 45
        ui.select("docker")
        with patch.object(messagebox, "askyesno", return_value=False) as ask, patch.object(sp, "Popen") as popen:
            ui.start("setup")
            assert ask.call_count == 1 and ask.call_args.kwargs["default"] == "no" and not ui.busy
            ui.entry.set("--privileged")
            ui.start("run")
            assert not ui.busy and "Enter one" in ui.status["text"]
            ui.entry.set("docker.io/library/alpine:latest")
            ui.start("remove")
            assert ask.call_count == 2 and not popen.called
        ui.select("flatpak")
        def mock_list(events, *_):
            events.put(("log", "org.gnome.Calculator\n"))
            events.put(("list", ["org.gnome.Calculator"]))
        with patch.dict(ui.start.__globals__, operate=mock_list):
            ui.start("list")
            assert ui.busy and str(ui.entry["state"]) == "disabled"
            ui.select("fex")
            assert ui.tool == "flatpak"
            root.after(400, root.quit)
            root.mainloop()
            assert not ui.busy and ui.entry.get() == "org.gnome.Calculator"
            assert "Calculator" in ui.log.get("1.0", "end")
        root.destroy()
    print("Verified Tk views, cancel controls, working state and installed selection")
else:
    assert assets != Path("/tmp"), "CI needs xvfb-run"
    print("Tk display test requires Xvfb")
