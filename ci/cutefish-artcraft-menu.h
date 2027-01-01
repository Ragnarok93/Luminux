// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "base/timer.h"
#include "compositor/menu_model.h"
#include "input/seat.h"
#include "shell/common/task_windows.h"
#include "wm/activation.h"
#include "wm/window.h"
#include "wm/window_manager.h"
#include "cutefish-artcraft-actions.h"
#include "cutefish-artcraft-policy.h"
#include <chrono>
#include <linux/input-event-codes.h>
#include <map>
#include <memory>
#include <utility>

namespace cutefish::shell {

// Cutefish's own menu model, only for a client with no exported menu. The
// application owns the document, file picker, edit history and enabled state.
class ArtCraftMenu final : public compositor::MenuModel
{
    using Target = luminux::artcraft::Target;
    using Action = luminux::artcraft::Action;
    using Clock = std::chrono::steady_clock;

public:
    static auto fallback(wm::WindowManager *manager)
    {
        return [manager, last = std::weak_ptr<ArtCraftMenu>()](const TaskWindow &client)
                mutable -> std::shared_ptr<compositor::MenuModel> {
            if (!manager || !client.isTaskListWindow() || client.parent)
                return {};
            const Target target{client.id, client.pid, client.appId};
            const auto slug = target.slug();
            if (slug.empty())
                return {};
            if (auto menu = last.lock(); menu && target == menu->m_target)
                return menu; // a document title changed while its menu was open
            const auto entries = luminux::artcraft::actions(slug);
            if (entries.empty() || !target.matchesExecutable("/usr/bin/" + std::string(slug)))
                return {};
            auto menu = std::make_shared<ArtCraftMenu>(*manager, target, entries);
            last = menu;
            return menu;
        };
    }

    ArtCraftMenu(wm::WindowManager &manager, Target target, const std::vector<Action> &actions)
        : m_manager(manager), m_target(std::move(target))
    {
        append(-1, "");
        std::map<std::string, int32_t> menus;
        for (const auto &action : actions) {
            auto &parent = menus[action.menu];
            if (!parent)
                parent = append(0, action.menu);
            const auto id = append(parent, action.label);
            std::vector<std::string> keys{"Control"};
            if (action.shift)
                keys.emplace_back("Shift");
            keys.emplace_back(1, action.key);
            m_items[id].shortcut.emplace_back(std::move(keys));
            m_actions.emplace(id, action);
        }
        m_timer.setSingleShot(true);
        m_timer.onTimeout = [this] { dispatch(); };
    }

    const compositor::MenuItem *item(int32_t id) const override
    {
        return id >= 0 && size_t(id) < m_items.size() ? &m_items[id] : nullptr;
    }
    void refresh(int32_t id) override { menuUpdated(id); }
    void prepare(int32_t id) override
    {
        if (const auto *parent = item(id); parent && id > 0) {
            const bool enabled = m_target.active(m_manager);
            for (const auto child : parent->children)
                m_items[child].enabled = enabled;
        }
    }
    void opened(int32_t) override {}
    void closed(int32_t) override {}

    void activate(int32_t id) override
    {
        if (!m_actions.contains(id) || !m_items[id].enabled || !m_target.active(m_manager))
            return;
        // Let the menu release its keyboard grab. The timer belongs to this
        // window's model and is cancelled when Cutefish switches menus.
        m_pending = id;
        m_deadline = Clock::now() + std::chrono::milliseconds(600);
        m_timer.start(std::chrono::milliseconds(16));
    }

private:
    int32_t append(int32_t parent, const std::string &label)
    {
        const auto id = int32_t(m_items.size());
        auto &entry = m_items.emplace_back();
        entry.id = id;
        entry.label = label;
        entry.parent = parent;
        entry.childrenLoaded = true;
        if (parent >= 0) {
            m_items[parent].hasSubmenu = true;
            m_items[parent].children.push_back(id);
        }
        return id;
    }

    void dispatch()
    {
        if (Clock::now() > m_deadline || !m_target.active(m_manager))
            return;
        auto *seat = m_manager.seat();
        if (!seat || !m_manager.popupGrabs().empty())
            return;
        // A menu chosen by keyboard can fire before Enter is released. Never
        // combine a held key, mouse button or modifier with the shortcut.
        const auto &keys = seat->pressedKeys();
        if (!keys.empty() && !(keys.size() == 1 && (keys.contains(KEY_ENTER)
                || keys.contains(KEY_KPENTER) || keys.contains(KEY_SPACE))))
            return;
        if (!keys.empty() || seat->pressedButtons() != input::NoButton
                || seat->focusIsBorrowed() || m_manager.keyboardGrab() || !seat->focusedSurface()) {
            m_timer.start(std::chrono::milliseconds(16));
            return;
        }
        if (!m_target.focused(m_manager))
            return;
        const auto &action = m_actions.at(m_pending);
        // Match the client layout at the base shift level, including Caps
        // Lock and Cutefish's Latin key equivalents for non-Latin layouts.
        const auto *layout = seat->clientXkbTracker();
        uint32_t key = KEY_1;
        while (key <= KEY_SLASH && layout->latinKeysym(key) != uint32_t(action.key))
            ++key;
        if (key > KEY_SLASH
            || !m_target.matchesExecutable("/usr/bin/" + std::string(m_target.slug())))
            return;
        std::vector<uint32_t> codes{KEY_LEFTCTRL};
        if (action.shift)
            codes.push_back(KEY_LEFTSHIFT);
        codes.push_back(key);
        seat->tapKeys(Clock::now(), codes);
    }

    wm::WindowManager &m_manager;
    const Target m_target;
    std::vector<compositor::MenuItem> m_items;
    std::map<int32_t, Action> m_actions;
    int32_t m_pending = -1;
    Clock::time_point m_deadline;
    base::Timer m_timer;
};

} // namespace cutefish::shell
