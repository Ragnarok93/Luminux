#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dashboard for the persistent Debian guest. Run as the desktop user only."""
import grp
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess as sp
import sys
import threading

ADMIN = ["/usr/bin/sudo", "-n", "/usr/local/sbin/luminux-services"]
FEX = "/usr/local/sbin/kvm-fex"
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"
TOOLS = {
    "flatpak": ("Flatpak", "Flathub app ID", "org.gnome.Calculator",
                "Install ARM64 desktop apps for this user. Set up Flatpak to connect to Flathub."),
    "snap": ("Snap", "Snap name", "hello-world",
             "Only strictly confined snaps are supported. Use the main command to launch a snap."),
    "docker": ("Docker", "Container image", "docker.io/library/alpine:latest",
               "Use a full registry path. Docker access grants root privileges in this guest. Restart the workspace after setup."),
    "podman": ("Podman", "Container image", "docker.io/library/debian:trixie-slim",
               "Run rootless containers from a full registry path. Images are stored on the workspace disk."),
    "fex": ("FEX", "Debian package or command", "hello",
            "Install an amd64 Linux package by name. To run it, enter its executable name if different. Libraries have no launcher."),
}
CONTAINERS = ("docker", "podman")
VALID_ID = {
    "flatpak": r"(?:[A-Za-z_][A-Za-z_0-9]*\.){2,}[A-Za-z_][A-Za-z_0-9-]*",
    "snap": r"(?=[a-z0-9-]*[a-z])[a-z0-9]+(?:-[a-z0-9]+)*",
    "fex": r"[a-z0-9][a-z0-9.+-]{1,127}(?<![+-])(?::amd64)?",
}
IMAGE = (r"(?:(?:[a-z0-9]+(?:-[a-z0-9]+)*\.)+[a-z0-9-]+|localhost)(?::[0-9]{1,5})?"
         r"(?:/[a-z0-9]+(?:[._-]+[a-z0-9]+)*)+(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?")


def valid(tool, name, action):
    if tool == "fex" and action == "run":
        pattern = r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}"
    else:
        pattern = VALID_ID.get(tool, IMAGE)
    return len(name) <= (40 if tool == "snap" else 255) and bool(re.fullmatch(pattern, name))


def plan(tool, action, name=""):
    """No command interpreter. Only fixed provisioning verbs can request sudo."""
    if tool not in TOOLS:
        raise ValueError("Select an app source.")
    if action == "update":
        return [[*ADMIN, "update"]]
    if action == "setup":
        if tool == "fex":
            return [[*ADMIN, "fex", "setup"]]
        steps = [[*ADMIN, "setup", tool]]
        if tool == "flatpak":
            steps.append(["/usr/bin/flatpak", "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB])
        return steps
    exe = "/usr/bin/" + tool
    if action == "list":
        if tool == "flatpak":
            return [[exe, "list", "--user", "--app", "--columns=application"]]
        if tool == "snap":
            return [[exe, "list"]]
        if tool == "fex":
            return [[FEX, "status"], [FEX, "list"]]
        return [[exe, "image", "ls", "--format", "{{.Repository}}:{{.Tag}}"]]
    if action not in ("run", "install", "remove") or not valid(tool, name, action):
        label, hint, example, _ = TOOLS[tool]
        raise ValueError(f"Enter one {hint.lower()} for {label}, such as {example}.")
    if tool == "flatpak":
        if action == "run":
            return [[exe, "run", "--user", name]]
        if action == "install":
            return [[exe, "install", "--user", "--noninteractive", "--app", "flathub", name]]
        return [[exe, "uninstall", "--user", "--noninteractive", "--app", name]]
    if tool in CONTAINERS:
        if action == "run":
            return [[exe, "run", "--rm", "-it", "--pull=never", name]]
        if action == "remove":
            return [[exe, "image", "rm", name]]
        return [[exe, "pull", name]]
    if action == "run":
        return [[FEX if tool == "fex" else exe, "run", name]]
    return [[*ADMIN, tool, action, name]]


def installed(tool, output):
    result = set()
    for row in output.splitlines():
        fields = row.split()
        if not fields:
            continue
        name = fields[0]
        # Docker shortens docker.io/library/alpine to alpine in image ls.
        if tool == "docker" and ":" in name:
            if "/" not in name:
                name = "docker.io/library/" + name
            elif "." not in name.split("/", 1)[0] and ":" not in name.split("/", 1)[0] and not name.startswith("localhost/"):
                name = "docker.io/" + name
        if not valid(tool, name, "install"):
            continue
        if tool == "snap" and (len(fields) < 6 or
                set(fields[-1].split(",")) & {"classic", "devmode", "disabled", "jailmode", "dangerous",
                                               "base", "snapd", "kernel", "gadget"}):
            continue
        result.add(name)
    return sorted(result)


def warning(tool, action, name):
    if action == "setup" and tool == "docker":
        return ("Docker adds your account to the docker group. Programs running as you can then "
                "become root inside this guest and change files in shared Home. Only enable it for trusted "
                "workloads. Restart the workspace after setup. Continue?")
    if action == "setup" and tool == "fex":
        return ("Install the FEX interpreter and Debian amd64 libraries in this guest? "
                "Compatible x86-64 Linux programs will run under translation.")
    if action == "update":
        return "Update the guest system packages now? Save open work and keep the workspace running until the update finishes."
    if action == "remove":
        return f"Remove {name} from {TOOLS[tool][0]} in this workspace? Back up any important app data first."
    if action == "run" and tool in CONTAINERS:
        return (f"Start {name} in a temporary container? Files written inside the container "
                "are discarded when it exits. No Home folder is mounted.")
    return ""


def check_access(tool, action, name):
    if tool == "docker" and action in ("install", "list", "run", "remove"):
        try:
            if grp.getgrnam("docker").gr_gid in os.getgroups():
                return
        except KeyError:
            pass
        raise ValueError("Set up Docker, then stop and restart the workspace to activate group access.")
    if tool == "snap" and action == "run":
        # Enforce the same policy for names entered by hand as for the list.
        def snap(*args):
            return sp.check_output(["/usr/bin/snap", *args], text=True, timeout=10,
                                   stderr=sp.DEVNULL, env=dict(os.environ, LC_ALL="C"))
        if snap("debug", "confinement").strip() != "strict" or name not in installed("snap", snap("list", name)):
            raise ValueError("This snap is unavailable or strict confinement could not be verified.")


def graphics():
    try:
        with (Path(os.environ["XDG_RUNTIME_DIR"]) / "luminux-graphics").open() as stream:
            return stream.readline(380).strip() or "Renderer unverified"
    except (KeyError, OSError, UnicodeError):
        return "Renderer unverified"


def operate(events, tool, action, name, steps):
    """Drain tools off the Tk thread. Output stays in a bounded, in-memory log."""
    try:
        check_access(tool, action, name)
        if action == "run":
            # A held terminal keeps diagnostics visible for CLI tools and for
            # GUI applications that reject their display or sandbox at startup.
            title = f"{TOOLS[tool][0]} · {name}"
            proc = sp.Popen(["/usr/bin/xterm", "-hold", "-T", title, "-e", *steps[0]])
            events.put(("done", f"Opened a terminal for {name}. Check that window for output."))
            proc.wait()
            return
        for cmd in steps:
            listing = []
            with sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT,
                          env=dict(os.environ, LC_ALL="C.UTF-8", TERM="dumb")) as proc:
                for line in iter(lambda: proc.stdout.readline(4096), b""):
                    line = line.decode("utf-8", "replace")
                    events.put(("log", line))
                    if action == "list" and len(listing) < 4096:
                        listing.append(line)
                if proc.wait():
                    events.put(("error", f"{TOOLS[tool][0] if action != 'update' else 'Update'} stopped "
                                          f"(exit {proc.returncode}). Check the output below."))
                    return
        if action == "list":
            events.put(("list", installed(tool, "".join(listing))))
        elif action == "setup" and tool == "docker":
            events.put(("done", "Restart the workspace to activate Docker access."))
        else:
            events.put(("done", {"install": "Installed", "remove": "Removed", "setup": "Setup complete",
                                 "update": "Guest update complete"}[action] + (f" · {name}" if name else "")))
    except FileNotFoundError:
        events.put(("error", "A required tool is missing. Run Set up for this source and try again."))
    except (OSError, ValueError, sp.SubprocessError) as exc:
        events.put(("error", str(exc)))


class Dashboard:
    def __init__(self, root):
        import tkinter as tk
        from tkinter import ttk
        self.root, self.events, self.busy = root, queue.Queue(128), False
        root.title("Luminux · Workspace")
        root.geometry("948x590+86+26")
        root.minsize(860, 520)
        root.configure(bg="#f6f8fb")
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TButton", font=("DejaVu Sans", 10), padding=(12, 8), background="#e5ebf5",
                        foreground="#23344e", borderwidth=0)
        style.map("TButton", background=[("active", "#d7e2f4")])
        style.configure("Primary.TButton", foreground="white", background="#2958c6")
        style.map("Primary.TButton", background=[("disabled", "#aebad2"), ("active", "#214ba9")])
        style.configure("TCombobox", padding=7, arrowsize=15)
        self.actions = []

        def button(parent, text, command, primary=False):
            b = ttk.Button(parent, text=text, command=command, style="Primary.TButton" if primary else "TButton")
            self.actions.append(b)
            return b

        rail = tk.Frame(root, bg="#172b48", width=182)
        rail.grid(row=0, column=0, sticky="ns")
        rail.grid_propagate(False)
        rail.columnconfigure(0, weight=1)
        rail.rowconfigure(6, weight=1)
        tk.Label(rail, text="Workspace", bg="#172b48", fg="white", font=("DejaVu Sans", 15, "bold")).grid(
            row=0, padx=16, pady=(27, 22), sticky="w")
        self.tabs = {}
        for i, (tool, (title, *_)) in enumerate(TOOLS.items(), 1):
            b = tk.Button(rail, text=title, anchor="w", padx=15, pady=9, bd=0, relief="flat",
                          highlightbackground="#172b48", highlightcolor="#97bdff",
                          font=("DejaVu Sans", 11), fg="white", activebackground="#34588a",
                          activeforeground="white", command=lambda key=tool: self.select(key))
            b.grid(row=i, column=0, sticky="ew", padx=10, pady=2)
            self.tabs[tool] = b
            self.actions.append(b)
        button(rail, "Open terminal", self.terminal).grid(row=7, padx=12, pady=5, sticky="ew")
        button(rail, "Update guest", lambda: self.start("update")).grid(row=8, padx=12, pady=(4, 20), sticky="ew")

        body = tk.Frame(root, bg="#f6f8fb")
        body.grid(row=0, column=1, sticky="nsew", padx=25, pady=(18, 14))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(7, weight=1)
        def label(row, size=10, weight="normal", color="#40526e", **kw):
            widget = tk.Label(body, bg="#f6f8fb", fg=color, font=("DejaVu Sans", size, weight),
                              anchor="w", justify="left", **kw)
            widget.grid(row=row, column=0, columnspan=2, sticky="ew", pady=4)
            return widget

        self.title = label(0, 21, "bold", "#182942")
        self.title.grid_configure(columnspan=1)
        button(body, "Set up", lambda: self.start("setup")).grid(row=0, column=1, sticky="e")
        self.desc = label(1, wraplength=600)
        self.prompt = label(2, 10, "bold")
        self.prompt.grid_configure(pady=(12, 2))
        self.entry = ttk.Combobox(body, font=("DejaVu Sans", 11), height=10)
        self.entry.grid(row=3, column=0, sticky="ew", padx=(0, 9))
        button(body, "List installed", lambda: self.start("list")).grid(row=3, column=1, sticky="ew")
        commands = tk.Frame(body, bg="#f6f8fb")
        commands.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(13, 6))
        self.install = button(commands, "Install", lambda: self.start("install"), True)
        self.install.pack(side="left")
        for caption, action in (("Run", "run"), ("Remove", "remove")):
            button(commands, caption, lambda a=action: self.start(a)).pack(side="left", padx=(9, 0))
        self.progress = ttk.Progressbar(commands, mode="indeterminate", length=105)
        self.progress.pack(side="right")
        self.status = label(5, 10, wraplength=610)
        self.log = tk.Text(body, wrap="word", height=4, width=40, state="disabled", bg="#14233a", fg="#ecf3ff",
                           bd=0, padx=10, pady=9, font=("DejaVu Sans Mono", 9))
        self.log.grid(row=7, column=0, columnspan=2, sticky="nsew", pady=(2, 8))
        label(8, 9, wraplength=610, text=graphics())
        free = shutil.disk_usage("/").free / (1024 ** 3)
        label(9, 9, text=f"Debian 13 · ARM64   /   {free:.1f} GiB free at startup   /   Home shared with Cutefish")
        root.bind("<F5>", lambda _: self.start("list"))
        root.bind("<Control-t>", lambda _: self.terminal())
        self.select("flatpak")

    def select(self, tool):
        if self.busy:
            return
        self.tool = tool
        title, hint, example, description = TOOLS[tool]
        for key, button in self.tabs.items():
            button.configure(bg="#315991" if tool == key else "#172b48")
        self.title.configure(text=title)
        self.desc.configure(text=description)
        self.prompt.configure(text=f"{hint}   ·   {example}")
        self.install.configure(text="Pull image" if tool in CONTAINERS else "Install")
        self.entry.set("")
        self.entry.configure(values=())
        self.entry.focus_set()
        self.write("", clear=True)
        self.message("List installed items or enter a name. Use Set up before the first install.")

    def message(self, text, error=False):
        self.status.configure(text=text, fg="#a5222f" if error else "#26466c")

    def write(self, text, clear=False):
        self.log.configure(state="normal")
        if clear:
            self.log.delete("1.0", "end")
        self.log.insert("end", text.replace("\r", "\n"))
        self.log.delete("1.0", "end - 40000 chars")
        self.log.see("end")
        self.log.configure(state="disabled")

    def terminal(self):
        if not self.busy:
            try:
                proc = sp.Popen(["/usr/bin/xterm", "-T", "Debian workspace"])
                threading.Thread(target=proc.wait, daemon=True).start()
            except OSError:
                self.message("Couldn’t open the workspace terminal.", True)

    def start(self, action):
        from tkinter import messagebox
        if self.busy:
            return
        name = self.entry.get().strip() if action in ("install", "remove", "run") else ""
        try:
            steps = plan(self.tool, action, name)
        except ValueError as exc:
            self.message(str(exc), True)
            return
        question = warning(self.tool, action, name)
        if question and not messagebox.askyesno("Luminux workspace", question, parent=self.root, default="no"):
            return
        self.busy = True
        for widget in self.actions + [self.entry]:
            widget.configure(state="disabled")
        self.message({"setup": "Setting up", "list": "Checking installed items", "run": "Opening",
                      "install": "Installing", "remove": "Removing", "update": "Updating the guest"}[action] + "…")
        self.write("", clear=True)
        self.progress.start()
        threading.Thread(target=operate, args=(self.events, self.tool, action, name, steps), daemon=True).start()
        self.root.after(80, self.poll)

    def poll(self):
        for _ in range(35):
            try:
                event, value = self.events.get_nowait()
            except queue.Empty:
                break
            if event == "log":
                self.write(value)
                continue
            self.busy = False
            self.progress.stop()
            for widget in self.actions + [self.entry]:
                widget.configure(state="normal")
            if event == "list":
                self.entry.configure(values=value)
                self.message(f"Choose an entry from the list above ({len(value)} installed)." if value else
                             "No installed items found. Enter a name to install one.")
                if value:
                    self.entry.set(value[0])
            else:
                self.message(value[:240], event == "error")
            return
        self.root.after(80, self.poll)

    def close(self):
        if self.busy:
            self.root.iconify()
        else:
            self.root.destroy()


if __name__ == "__main__":
    if os.geteuid() == 0 or os.getenv("LUMINUX_SYSTEM_GUEST") != "1":
        sys.exit(64)
    import tkinter as tk
    window = tk.Tk()
    Dashboard(window)
    window.mainloop()
