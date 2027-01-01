// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-artcraft-policy.h"
#include <cassert>
#include <unistd.h>
#include <vector>

using luminux::artcraft::Target;

struct Window {
    Target identity{8, getpid(), "ai.storyteller.photocraft"};
    bool modal = false;
    Window *parent = nullptr;
    uint64_t id() const { return identity.id; }
    int64_t processId() const { return identity.pid; }
    std::string applicationId() const { return identity.appId; }
    bool isVisible() const { return true; }
    bool isResponsive() const { return true; }
    bool isShellWindow() const { return false; }
    bool isPopup() const { return false; }
    bool isModal() const { return modal; }
    Window *transientParent() const { return parent; }
    Window *rootSurface() { return this; }
};

struct Session {
    struct Modifiers { unsigned depressed = 0, latched = 0; } held;
    Window app, other;
    Window *active = &app, *focus = &app, *allowed = &app;
    bool borrowed = false, unlocked = true;
    std::vector<int> grabs;
    Session *activation() { return this; }
    Session *seat() { return this; }
    Session *clientXkbTracker() { return this; }
    Modifiers modifiers() const { return held; }
    Window *activeWindow() { return active; }
    Window *activatableFor(Window *) { return allowed; }
    Window *focusedSurface() { return focus; }
    bool focusIsBorrowed() const { return borrowed; }
    bool allowsActivation() const { return unlocked; }
    bool allowsFocus(Window *) const { return unlocked; }
    bool keyboardGrab() const { return false; }
    const auto &popupGrabs() const { return grabs; }
};

int main()
{
    Session session;
    const auto target = session.app.identity;
    assert(target.slug() == "photocraft");
    assert((Target{1, 1, "MaterialCraft"}.slug() == "materialcraft"));
    assert((Target{1, 1, "PhotoCraft"}.slug().empty()));
    assert((Target{1, 1, "other.ai.storyteller.photocraft"}.slug().empty()));
    assert((Target{1, 0, "MaterialCraft"}.slug().empty()));
    assert(target.matchesExecutable("/proc/self/exe"));
    assert(!target.matchesExecutable("/bin/sh"));
    assert(!target.matchesExecutable("/nonexistent/luminux"));

    assert(target.focused(session));
    session.focus = &session.other;
    assert(!target.focused(session));
    session.focus = &session.app;
    session.active = &session.other;
    assert(!target.focused(session));
    session.active = &session.app;
    session.app.parent = &session.other;
    assert(!target.focused(session));
    session.app.parent = nullptr;
    session.app.modal = true;
    assert(!target.focused(session));
    session.app.modal = false;
    session.allowed = &session.other;
    assert(!target.focused(session));
    session.allowed = &session.app;
    session.grabs.push_back(1);
    assert(!target.focused(session));
    session.grabs.clear();
    session.borrowed = true;
    assert(!target.focused(session));
    session.borrowed = false;
    session.held.depressed = 1;
    assert(!target.focused(session));
    session.held.depressed = 0;
    session.held.latched = 1;
    assert(!target.focused(session));
    session.held.latched = 0;
    session.unlocked = false;
    assert(!target.focused(session));
    session.unlocked = true;
    assert(target.focused(session));
    ++session.app.identity.id;
    assert(!target.focused(session));
    session.app.identity = target;
    ++session.app.identity.pid;
    assert(!target.focused(session));
    session.app.identity = target;
    session.app.identity.appId = "ai.storyteller.filmcraft";
    assert(!target.focused(session));
}
