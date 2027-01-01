// SPDX-License-Identifier: GPL-3.0-or-later
// Exercise the same importer and registrar as the ARM64 compositor. Xvfb
// supplies a real XID and an actual application, but no desktop menu bar.
#include "base/event_loop.h"
#include "shell/menubar/app_menu_registrar.h"
#include "shell/menubar/gtk_menu.h"
#include "shell/menubar/cutefish-menu-policy.h"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <string>

using namespace cutefish;
using namespace std::chrono_literals;
using Item = compositor::MenuItem;

static const Item *find(const shell::GtkMenu &menu, const Item *parent, const std::string &label)
{
    if (parent)
        for (auto id : parent->children)
            if (auto *child = menu.item(id); child && compositor::plainMenuLabel(child->label).starts_with(label))
                return child;
    return nullptr;
}

// Geany rebuilds the per-filetype template submenus on Reload Configuration.
// Observe End before destroying the importer, so normal teardown cannot
// masquerade as reclamation of an unreachable group.
static void reloadTemplates(base::EventLoop &loop, shell::GtkMenu &menu, int &phase, int &previous)
{
    const auto *file = find(menu, &menu.root(), "File");
    const auto *templates = find(menu, file, "New (with Template)");
    const auto *python = find(menu, templates, "Python");
    const auto *reload = find(menu, find(menu, &menu.root(), "Tools"), "Reload Configuration");
    const auto filename = [](int n) { return "luminux" + std::to_string(n) + ".py"; };
    const auto *current = find(menu, python, filename(phase));
    if (!reload || !current || !find(menu, python, "constant.py") || !std::ifstream("exercise"))
        return;
    if (phase > 0) {
        if (find(menu, python, filename(phase - 1)) || previous == current->id) {
            std::cerr << "Stale template survived a menu replacement\n";
            loop.quit(6);
            return;
        }
        std::ifstream monitor("subscriptions");
        std::string line;
        int ended = 0;
        while (std::getline(monitor, line))
            ended += line.find("member=End") != std::string::npos;
        if (ended < phase || (phase == 2 && !std::ifstream("activated")))
            return;
        std::cout << "Loaded " << filename(phase) << " with " << ended << " live End calls" << std::endl;
        if (phase == 2) {
            loop.quit();
            return;
        }
    }
    if (!luminux::menus::actionable(menu, reload->id))
        return;
    const std::filesystem::path path("geany-test/templates/files");
    std::filesystem::rename(path / filename(phase), path / filename(phase + 1));
    previous = current->id;
    ++phase;
    menu.activate(reload->id);
}

int main(int argc, char **argv)
{
    const bool templates = argc == 2 && std::string(argv[1]) == "--templates";
    base::EventLoop loop;
    auto *bus = base::dbus::Connection::session(&loop);
    if (!bus)
        return 1;
    shell::AppMenuRegistrar registrar(bus);
    if (!registrar.registerService())
        return 2;
    std::unique_ptr<shell::GtkMenu> menu;
    int phase = 0;
    int previous = -1;
    auto started = std::chrono::steady_clock::now();
    loop.startTimer(15s, false, [&] {
        std::cerr << "Timed out at phase " << phase << '\n';
        loop.quit(3);
    });
    loop.startTimer(25ms, true, [&] {
        if (!menu) {
            std::ifstream input("address");
            compositor::GtkMenuAddress a;
            if (!(input >> a.busName >> a.menubarPath >> a.unityPath))
                return;
            if (!a.busName.starts_with(':') || !a.menubarPath.starts_with("/org/luminux/Menu/")
                || a.menubarPath != a.unityPath) {
                loop.quit(4);
                return;
            }
            started = std::chrono::steady_clock::now();
            menu = std::make_unique<shell::GtkMenu>(bus, a);
            return;
        }
        if (!menu->root().childrenLoaded)
            return;
        if (templates) {
            reloadTemplates(loop, *menu, phase, previous);
            return;
        }
        const auto *file = find(*menu, &menu->root(), "File");
        const auto *open = find(*menu, file, "Open");
        const auto *wrap = find(*menu, find(*menu, &menu->root(), "Options"), "Word Wrap");
        const auto *undo = find(*menu, find(*menu, &menu->root(), "Edit"), "Undo");
        if (!phase) {
            auto elapsed = std::chrono::steady_clock::now() - started;
            std::cout << "Tree observed in " << std::chrono::duration_cast<std::chrono::milliseconds>(elapsed).count()
                      << " ms (25 ms polling interval)\n";
            for (auto id : menu->root().children)
                std::cout << "Menu " << menu->item(id)->label << '\n';
            std::cout << std::flush;
            phase = 1;
        }
        if (!open || !wrap || !undo || !std::ifstream("exercise"))
            return;
        if (phase == 1) {
            if (undo->enabled || wrap->toggle == Item::Toggle::None || open->shortcut.empty()
                || !luminux::menus::actionable(*menu, wrap->id)) {
                std::cerr << "Unexpected initial enabled state, toggle type or shortcut\n";
                loop.quit(5);
                return;
            }
            previous = wrap->toggleState;
            menu->activate(wrap->id);
            phase = 2;
        } else if (phase == 2 && previous != wrap->toggleState) {
            std::cout << "Options > Word Wrap changed from " << previous << " to " << wrap->toggleState << '\n';
            menu->aboutToShow(file->id);
            phase = 3;
        } else if (phase == 3 && luminux::menus::actionable(*menu, open->id)) {
            menu->activate(open->id);
            menu->closed(file->id);
            std::cout << "File > Open dispatched" << std::endl;
            phase = 4;
        } else if (phase == 4 && std::ifstream("dialog")) {
            loop.quit();
        }
    });
    return loop.run();
}
