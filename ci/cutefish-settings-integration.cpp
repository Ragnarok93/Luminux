// SPDX-License-Identifier: GPL-3.0-or-later
// Loaded as a native Cutefish Settings page. The same unprivileged helper
// handles policy changes, desktop discovery and the Store's compatibility data.
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <memory>
#include <string>
#include <vector>

#include "base/file_watcher.h"
#include "base/i18n.h"
#include "base/paths.h"
#include "base/process.h"
#include "base/strings.h"
#include "base/timer.h"
#include "ui/dialog_window.h"
#include "widgets/card.h"
#include "widgets/listrow.h"
#include "widgets/rowcombobox.h"
#include "widgets/searchfield.h"
#include "widgets/sections.h"
#include "widgets/standardbutton.h"
#include "window/page.h"
#include "window/pagelist.h"
#include "window/settingswindow.h"

namespace settings {
namespace {
using cutefish::i18n::tr;
namespace base = cutefish::base;

struct MenuApp {
    std::string id, name, status, reason, toolkit, version, package;
    bool allowed;
};

class IntegrationPage : public Page
{
public:
    explicit IntegrationPage(SettingsWindow& window) : Page(window, tr("App Integration"))
    {
        auto* section = content()->addChild<Section>(tr("Menu Bar"));
        auto* policy = section->addChild<Card>(Card::Style::List);
        automatic = policy->addChild<SwitchRow>(tr("Automatic global menus"));
        automatic->setMinimumRowHeight(48);
        automatic->onToggled = [this](bool on) { run({"automatic", on ? "on" : "off"}); };
        reapply = policy->addChild<ListRow>(tr("Reapply to installed apps"));
        reapply->setMinimumRowHeight(48);
        reapply->onClicked = [this] { run({"reapply"}); };
        note = section->addChild<Footnote>();

        section = content()->addChild<Section>(tr("Installed apps"));
        search = section->addChild<SearchField>();
        search->setPlaceholder(tr("Search by app, toolkit or status"));
        search->onTextChanged = [this] { filter(); };
        details = section->addChild<Card>(Card::Style::List);
        auto* row = details->addChild<ComboRow>(tr("App"));
        row->setMinimumRowHeight(48);
        picker = row->control();
        picker->onActivated = [this](int index) { select(index); };
        enabled = details->addChild<SwitchRow>(tr("Allow integration"));
        enabled->setMinimumRowHeight(48);
        enabled->onToggled = [this](bool on) {
            if (!selected.empty())
                run({on ? "enable" : "disable", selected});
        };
        status = details->addChild<InfoRow>(tr("Compatibility"));
        toolkit = details->addChild<InfoRow>(tr("Toolkit"));
        version = details->addChild<InfoRow>(tr("Version"));
        desktop = details->addChild<InfoRow>(tr("Desktop ID"));
        reason = section->addChild<Footnote>();

        restore = content()->addChild<StandardButton>(tr("Restore original menus…"));
        restore->onClicked = [this] {
            confirmation = std::make_unique<cutefish::ui::ConfirmDialog>(
                &settingsWindow().window(), tr("Restore original menus?"),
                tr("This turns off automatic integration and clears all per-app menu choices. "
                   "Your documents and app settings stay in place."));
            confirmation->setConfirmText(tr("Restore"));
            confirmation->setCancelText(tr("Cancel"));
            confirmation->onAccepted = [this] { run({"restore"}); };
            confirmation->show();
        };

        timeout.setSingleShot(true);
        timeout.onTimeout = [this] { worker.kill(); };
        refresh.setSingleShot(true);
        refresh.onTimeout = [this] {
            if (worker.isRunning())
                pending = true;
            else
                run({"rows"});
        };
        worker.onFinished = [this](int code, bool crashed) {
            timeout.stop();
            if (crashed || code != 0)
                return failed();
            if (mutating || pending)
                return run({"rows"});
            if (!load(worker.standardOutput()))
                return failed();
            if (!cacheWatch.isActive()) {
                const char* cache = std::getenv("XDG_CACHE_HOME");
                std::string folder = cache && *cache ? cache : base::paths::cacheHome();
                cacheWatch = base::FileWatch::file(folder + "/luminux/menus.json", [this] { queueRefresh(); });
            }
            watchReports(); // The first rows request may have created the directory.
        };
        watchReports();
        run({"rows"});
    }

private:
    void queueRefresh()
    {
        refresh.start(std::chrono::milliseconds(300));
    }

    void watchReports()
    {
        if (reportWatch.isActive())
            return;
        const char* runtime = std::getenv("XDG_RUNTIME_DIR");
        std::string folder = runtime && *runtime ? runtime : "/tmp/w";
        reportWatch = base::FileWatch::directory(folder + "/luminux-menus", [this](const std::string& name) {
            // The helper itself opens the lock and updates policy. Only
            // exporter reports should schedule a fresh read of those files.
            if (name.empty())
                reportWatch.reset();
            if (name.empty() || name.ends_with(".event"))
                queueRefresh();
        }, [this] { queueRefresh(); });
    }

    void run(std::vector<std::string> args)
    {
        if (worker.isRunning())
            return;
        pending = false;
        refresh.stop();
        mutating = args[0] != "rows";
        automatic->setEnabled(false);
        reapply->setEnabled(false);
        restore->setEnabled(false);
        details->setEnabled(false);
        note->setText(mutating ? tr("Applying menu settings…") : tr("Checking installed apps…"));
        args.insert(args.begin(), {"-I", "/tmp/menu_integration.py"});
        if (!worker.start("/usr/bin/python3", args))
            return failed();
        timeout.start(std::chrono::seconds(45));
    }

    void failed()
    {
        // A switch can move before the operation completes. Never leave an
        // unacknowledged visual state in place after a failed operation.
        automatic->setChecked(autoSaved);
        filter();
        reapply->setEnabled(true);
        note->setText(tr("Could not read or save menu settings. Reapply to retry, or restart the desktop."));
    }

    bool load(const std::string& data)
    {
        auto lines = base::strings::splitViews(data, '\n', base::strings::SplitBehavior::SkipEmptyParts);
        if (lines.empty() || (lines[0] != "0" && lines[0] != "1"))
            return false;
        std::vector<MenuApp> next;
        for (size_t i = 1; i < lines.size(); ++i) {
            auto f = base::strings::split(lines[i], '\t');
            if (f.size() != 8 || f[0].empty() || (f[4] != "0" && f[4] != "1"))
                return false;
            next.push_back({f[0], f[1], f[2], f[3], f[5], f[6], f[7], f[4] == "1"});
        }
        apps = std::move(next);
        autoSaved = lines[0] == "1";
        automatic->setChecked(autoSaved);
        automatic->setEnabled(true);
        reapply->setEnabled(true);
        restore->setEnabled(true);
        details->setEnabled(true);
        note->setText(autoSaved
            ? tr("Reopen apps to apply changes. Apps without a compatible menu keep their own controls.")
            : tr("Automatic integration is off. Per-app choices apply when you turn it back on."));
        filter();
        return true;
    }

    void filter()
    {
        // Hold only the filtered indices and the current desktop ID, so a
        // package refresh can preserve selection even if app order changes.
        const auto query = base::strings::toAsciiLower(search->text());
        shown.clear();
        std::vector<std::string> names;
        int index = 0;
        for (size_t i = 0; i < apps.size(); ++i) {
            const auto& app = apps[i];
            if (!query.empty() && base::strings::toAsciiLower(app.name + " " + app.id + " " + app.package
                    + " " + app.toolkit + " " + app.status).find(query) == std::string::npos)
                continue;
            if (app.id == selected)
                index = int(shown.size());
            shown.push_back(i);
            names.push_back(app.name);
        }
        details->setVisible(!shown.empty());
        picker->setItems(std::move(names));
        picker->setCurrentIndex(shown.empty() ? -1 : index);
        select(picker->currentIndex());
    }

    void select(int index)
    {
        if (index < 0 || size_t(index) >= shown.size()) {
            selected.clear();
            reason->setText(tr("No matching apps."));
            return;
        }
        const auto& app = apps[shown[size_t(index)]];
        selected = app.id;
        enabled->setChecked(app.allowed);
        status->setValue(app.status);
        toolkit->setValue(app.toolkit);
        version->setValue(app.version);
        desktop->setValue(app.id);
        reason->setText(app.reason);
    }

    SwitchRow *automatic, *enabled;
    ListRow* reapply;
    Footnote *note, *reason;
    Card* details;
    SearchField* search;
    RowComboBox* picker;
    InfoRow *status, *toolkit, *version, *desktop;
    StandardButton* restore;
    std::unique_ptr<cutefish::ui::ConfirmDialog> confirmation;
    std::vector<MenuApp> apps;
    std::vector<size_t> shown;
    std::string selected;
    bool mutating = false, autoSaved = false, pending = false;
    base::Process worker;
    base::Timer timeout, refresh;
    base::FileWatch cacheWatch, reportWatch;
};
} // namespace

static const PageRegistration integration("integration", [](SettingsWindow& window) {
    return std::make_unique<IntegrationPage>(window);
});
} // namespace settings
