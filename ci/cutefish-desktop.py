#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Give the bundled Files daemon a private connection for desktop icons."""
from pathlib import Path


def change(name, old, new):
    path = Path("src") / name
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"Unexpected desktop integration point in {path}: {old[:50]}")
    path.write_text(source.replace(old, new))


# The normal trusted shell can also capture outputs and manage the clipboard.
# Files only needs the desktop protocol. Track the actual client object, never
# a PID, socket pathname, application id, or a user-provided file descriptor.
clients = "wayland/privileged_client"
change(clients + ".h", "    int createCaptureConnection();", """    int createCaptureConnection();
    int createDesktopConnection();
    bool isDesktop(const wl_client *client) const { return client && client == m_desktop.client; }
    void addDesktopGlobal(wl_global *global)
    {
        addPrivateGlobal(global);
        m_desktopGlobal = global;
    }""")
change(clients + ".h", '    TrustedConnection m_shell {nullptr, "shell", {}, false};',
       '''    TrustedConnection m_shell {nullptr, "shell", {}, false};
    TrustedConnection m_desktop {nullptr, "desktop", {}, false};
    wl_global *m_desktopGlobal = nullptr;''')
change(clients + ".cpp", "    forget(m_shell);", """    forget(m_desktop);
    m_desktopGlobal = nullptr;
    forget(m_shell);""")
change(clients + ".cpp", "        return it->second && it->second(client);",
       "        return !self->isDesktop(client) && it->second && it->second(client);")
change(clients + ".cpp", "    return self->isTrusted(client);",
       """    return self->isTrusted(client)
            || (global == self->m_desktopGlobal && self->isDesktop(client));""")
change(clients + ".cpp", "int PrivilegedClients::createCaptureConnection()", """int PrivilegedClients::createDesktopConnection()
{
    if (!m_display || m_desktop.client)
        return -1;
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair) != 0)
        return -1;
    // adopt owns the compositor end even on failure.
    if (!adopt(m_desktop, pair[0])) {
        close(pair[1]);
        return -1;
    }
    return pair[1];
}

int PrivilegedClients::createCaptureConnection()""")

protocol = "wayland/protocols/cutefish_shell.cpp"
change(protocol, "    shell->privileged()->addPrivateGlobal(global);",
       "    shell->privileged()->addDesktopGlobal(global);")
change(protocol, "    if (!shell->privileged()->isTrusted(client)) {",
       "    if (!shell->privileged()->isTrusted(client) && !shell->privileged()->isDesktop(client)) {")
# Fail closed if a future compositor starts offering other shell roles.
source = (Path("src") / protocol).read_text()
roles = source.split("roleFromWayland(uint32_t role)", 1)[1].split("class CutefishShellSurface", 1)[0]
if roles.count("case ") != 1 or "case CUTEFISH_SHELL_SURFACE_V1_ROLE_DESKTOP:" not in roles:
    raise ValueError("Review the updated private shell protocol before sharing it with Files")

header = "core/compositor_shell.h"
shell = "core/compositor_shell.cpp"
change(header, '#include "base/dbus.h"',
       '#include "base/dbus.h"\n#include "base/file_watcher.h"\n#include "base/process.h"')
change(header, "    void initShell();", """    void initShell();
    bool startDesktopFiles();
    base::FileWatch m_filesWatch;
    base::Timer m_filesTimer {mainLoop()};
    std::unique_ptr<base::Process> m_desktopFiles;""")
change(shell, "#include <malloc.h>", "#include <malloc.h>\n#include <sys/stat.h>")
change(shell, "    if (!m_options.shellControlSocket.empty()) {",
       "    if (!m_options.noDrm && !m_options.shellControlSocket.empty()) {")
change(shell, "    m_shell.reset();", """    m_filesWatch.reset();
    m_filesTimer.stop();
    m_desktopFiles.reset();
    m_shell.reset();""")

# Only the private nested session uses this launcher. The login shell exits
# initShell early. The session script can still start Files without icons if
# the kernel or toolkit cannot pass the descriptor.
change(shell, """}

shell::ScreenCaptureServices CompositorShell::screenCaptureServices""", """    if (m_options.noDrm && m_options.socketName == "cutefish-0") {
        // Files owns all subsequent browser windows and dialogs. Its first
        // EGL context must use the same verified route as later launches.
        // Allow for the first frame, wayland-info and both timed client
        // probes with retries, including PRoot scheduling overhead.
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(90);
        const auto startWhenReady = [this, deadline] {
            const bool ready = shell::ApplicationLauncher::clientReady();
            if (!ready && std::chrono::steady_clock::now() < deadline)
                return;
            m_filesWatch.reset();
            m_filesTimer.stop();
            if (!ready || !startDesktopFiles())
                CF_WARNING(cfWayland) << "Files desktop unavailable, continuing without icons";
        };
        // Register before testing so the atomic rename cannot be missed.
        // Keep a bounded backup for PRoot or kernels without file events.
        m_filesWatch = base::FileWatch::file(shell::ApplicationLauncher::clientStatus, startWhenReady, mainLoop());
        m_filesTimer.onTimeout = startWhenReady;
        m_filesTimer.start(std::chrono::milliseconds(m_filesWatch.isActive() ? 1000 : 100));
        startWhenReady();
    }
}

bool CompositorShell::startDesktopFiles()
{
    constexpr const char *program = "/tmp/cutefish-filemanager";
    struct stat info {};
    if (!m_globals || geteuid() == 0 || geteuid() != getuid()
        || lstat(program, &info) != 0 || !S_ISREG(info.st_mode) || info.st_nlink != 1
        || (info.st_mode & (S_ISUID | S_ISGID | S_IWGRP | S_IWOTH)) || access(program, X_OK) != 0)
        return false;

    // Use the normal nested Wayland socket for application windows and a
    // second connection exclusively for the transparent desktop surface.
    auto environment = childEnvironment();
    std::erase_if(environment, [](const std::string &entry) {
        return entry.starts_with("WAYLAND_SOCKET=") || entry.starts_with("LUMINUX_PARENT_DISPLAY=")
                || entry.starts_with("LUMINUX_FILE_DIALOGS=") || entry.starts_with("LUMINUX_REQUIRE_ZINK=")
                || entry.starts_with("NODEVICE_SELECT=") || entry.starts_with("GALLIUM_DRIVER=")
                || entry.starts_with("MESA_LOADER_DRIVER_OVERRIDE=") || entry.starts_with("LIBGL_KOPPER_DRI2=")
                || entry.starts_with("LIBGL_ALWAYS_SOFTWARE=");
    });
    environment.emplace_back("LUMINUX_FILE_DIALOGS=1");

    auto files = std::make_unique<base::Process>(mainLoop());
    files->setEnvironment(std::move(environment));
    files->setOutputForwarded(true);
    const int connection = m_globals->privileged()->createDesktopConnection();
    if (connection < 0)
        return false;
    // The session wrapper only sets the environment and execs the fixed
    // binary. Files marks the socket close-on-exec before opening windows.
    files->setInheritedFd(connection);
    const bool started = files->start(shell::ApplicationLauncher::clientLauncher,
            {program, "--daemon", "--desktop-socket", std::to_string(base::Process::kInheritedFd)});
    close(connection);
    if (started)
        m_desktopFiles = std::move(files);
    return started;
}

shell::ScreenCaptureServices CompositorShell::screenCaptureServices""")
