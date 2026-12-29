#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Adapt the pinned Cutefish Files client. Run in its source root."""
from pathlib import Path


def change(name, old, new):
    path = Path("src") / name
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"Unexpected Files source in {path}: {old[:50]}")
    path.write_text(source.replace(old, new))


# Make Photos the display name everywhere, including path crumbs. Leave
# the actual XDG Pictures directory in place on internal and external Home.
change("core/standardfolders.cpp", 'trNoop("Pictures")', 'trNoop("Photos")')

model = "model/places.cpp"
change(model, 'static constexpr const char* kFavorites =', '''// Each browser window has its own PlacesModel.
static base::Signal<const PlacesModel*> savedPlaces;

static constexpr const char* kFavorites =''')
path = Path("src") / model
source = path.read_text()
start = source.index("    using base::paths::userDirectory;")
end = source.index("    if (volumes) {", start)
change(model, source[start:end], '''    loadFavorites();
    m_subscriptions.push_back(savedPlaces.connect([this](const PlacesModel* source) {
        if (source != this && source->m_settingsFile == m_settingsFile) {
            loadFavorites();
            favoritesChanged.emit();
            changed.emit();
        }
    }));

''')
change("model/places.h", "    void saveFavorites();", """    void loadFavorites();
    void saveFavorites();""")
change(model, "void PlacesModel::saveFavorites()", '''void PlacesModel::loadFavorites()
{
    using base::paths::userDirectory;
    const std::vector<std::pair<std::string, std::string>> defaults = {
        {homePath(), "folder-home"},
        {userDirectory(UserDirectory::Desktop), "folder-desktop"},
        {userDirectory(UserDirectory::Pictures), "folder-picture"},
        {userDirectory(UserDirectory::Videos), "folder-video"},
        {userDirectory(UserDirectory::Documents), "folder-documents"},
    };
    std::vector<Place> pins;
    std::set<std::string> seen;
    base::Settings settings(m_settingsFile);
    // On an older setup, merge the five shortcuts with the user's existing
    // bookmarks. After the first edit the saved order (even empty) wins.
    if (!settings.boolValue("Sidebar/luminuxFolders")) {
        for (const auto& [path, icon] : defaults) {
            if (path.empty() || path.front() != '/' || seen.contains(cleanPath(path)))
                continue;
            // Only create missing standard directories directly under Home.
            // Never replace files, follow dangling links or manufacture mount points.
            if (!isDirectory(path) && parentPath(path) == homePath())
                ::mkdir(path.c_str(), 0755);
            if (!isDirectory(path))
                continue;
            const std::string local = cleanPath(path);
            if (seen.insert(local).second) {
                Place place = folderPlace(local);
                place.iconName = icon;
                pins.push_back(place);
            }
        }
    }
    for (const auto& entry : settings.stringListValue("Sidebar/favorites")) {
        const auto local = base::url::toLocalFile(entry);
        if (!local)
            continue;
        const std::string path = cleanPath(*local);
        if (!seen.insert(path).second)
            continue;
        // Keep pins for unmounted drives. Do not create a directory for them.
        Place place = folderPlace(path);
        for (const auto& [folder, icon] : defaults) {
            if (path == folder) {
                place.iconName = icon;
                break;
            }
        }
        pins.push_back(place);
    }
    for (auto& pin : pins)
        pin.category = kFavorites;
    m_items.erase(m_items.begin(), m_items.begin() + favoriteCount());
    m_items.insert(m_items.begin(), pins.begin(), pins.end());
}

void PlacesModel::saveFavorites()''')
change(model, '''    settings.setValue("Sidebar/favorites", urls);
    settings.sync();
    favoritesChanged.emit();''', '''    settings.setValue("Sidebar/favorites", urls);
    settings.setValue("Sidebar/luminuxFolders", true);
    if (settings.sync())
        savedPlaces.emit(this);
    else {
        loadFavorites();
        saveFailed.emit();
    }
    favoritesChanged.emit();''')
change("model/places.h", "    base::Signal<> favoritesChanged;", """    base::Signal<> favoritesChanged;
    base::Signal<> saveFailed;""")

# Use the same button and layout metrics as the native new-tab control.
sidebar = "views/sidebar.cpp"
change(sidebar, '#include "ui/icon.h"', '#include "ui/icon.h"\n#include "ui/header_button.h"')
change("views/sidebar.h", "    void connectToServer();", """    void connectToServer();
    std::function<void()> onAddFavorite;""")
change(sidebar, '        m_favorites = addChild<ui::Label>(tr("Favorites"));', '''        m_favorites = addChild<ui::Label>(tr("Favorites"));
        m_favorites->setElide(ui::Label::Elide::Right);
        m_add = addChild<ui::HeaderButton>("add", 30);
        m_add->setName("addToFavorites");
        m_add->setToolTip(tr("Add current folder to Favorites (Ctrl+D)"));
        m_add->onClicked = [this] {
            if (m_sidebar->onAddFavorite)
                m_sidebar->onAddFavorite();
        };''')
change(sidebar, '    ui::Label* m_favorites;', '''    ui::Label* m_favorites;
    ui::HeaderButton* m_add;''')
change(sidebar, '''        m_favorites->setGeometry({inset + kSmallSpacing, 0, std::max(0.0, width - inset - kSmallSpacing), headerHeight});''',
       '''        const double buttonX = snap(width - inset - 30);
        m_favorites->setGeometry({inset + kSmallSpacing, 0, std::max(0.0, buttonX - inset - kSmallSpacing), headerHeight});
        m_add->setGeometry({buttonX, snap(1), snap(30), snap(30)});''')

browser = "views/folderwindow.cpp"
change(browser, '#include "base/event_loop.h"', '#include "base/event_loop.h"\n#include "base/url.h"')
change("views/folderwindow.h", "    void addShortcuts();", """    void addShortcuts();
    void editFavorite(const std::string& folder, bool remove = false);""")
change(browser, '''    m_sidebar = m_root->sidebar;''', '''    m_sidebar = m_root->sidebar;
    m_sidebar->onAddFavorite = [this] {
        if (FolderPage* page = currentPage())
            editFavorite(page->currentUrl());
    };
    m_subscriptions.push_back(m_sidebar->places().saveFailed.connect([this] {
        notify(tr("Could not save Favorites. Check the space and permissions in Home."));
    }));''')
change(browser, "void FolderWindow::addShortcuts()", '''void FolderWindow::editFavorite(const std::string& folder, bool remove)
{
    auto& places = m_sidebar->places();
    const std::string local = base::url::toLocalFile(folder).value_or(folder);
    const std::string url = local.starts_with('/') ? base::url::fromLocalFile(cleanPath(local)) : std::string();
    for (int i = 0; i < places.favoriteCount(); ++i) {
        if (places.at(i).url != url)
            continue;
        if (remove)
            places.removeFavorite(i);
        else
            notify(tr("Already in Favorites. Open another folder and click + to add it."));
        return;
    }
    if (remove)
        notify(tr("This folder is not in Favorites."));
    else if (url.empty() || !places.addFavorites({url}, places.favoriteCount()))
        notify(tr("Open a local folder to add it to Favorites."));
}

void FolderWindow::addShortcuts()''')
change(browser, """    window.addShortcut(ui::ControlModifier, 't', [this] {""", """    window.addShortcut(ui::ControlModifier, 'd', m_sidebar->onAddFavorite);
    window.addShortcut(ui::ControlModifier | ui::ShiftModifier, 'd', [this] {
        if (FolderPage* page = currentPage())
            editFavorite(page->currentUrl(), true);
    });
    window.addShortcut(ui::ControlModifier, 't', [this] {""")
change(browser, '''    m_menu = createFolderMenu(page->model());''', '''    m_menu = createFolderMenu(page->model());
    if (m_kind == Kind::Browser) {
        const auto& model = page->model();
        const auto path = model.hasSelection() ? model.selectedPath() : page->currentUrl();
        const std::string local = base::url::toLocalFile(path).value_or(path);
        if (local.starts_with('/')) {
            auto& places = m_sidebar->places();
            const std::string url = base::url::fromLocalFile(cleanPath(local));
            if (places.canAddFavorites({url})) {
                bool pinned = false;
                for (int i = 0; i < places.favoriteCount(); ++i)
                    pinned |= places.at(i).url == url;
                m_menu->addSeparator();
                m_menu->addItem(pinned ? tr("Remove from Favorites") : tr("Add to Favorites"),
                                [this, local, pinned] { editFavorite(local, pinned); });
            }
        }
    }''')
change(browser, '''        go->setItemKeyEquivalent(location, "l", control);''', '''        go->setItemKeyEquivalent(location, "l", control);
        const size_t pin = go->addItem(tr("Add Current Folder to Favorites"), m_sidebar->onAddFavorite);
        go->setItemKeyEquivalent(pin, "d", control);''')

# The appearance service stores color/image mode independently from the
# selected file. Selecting a picture must also leave solid-color mode.
folder = "model/foldermodel.cpp"
change(folder, '    return mimeType == "image/jpeg" || mimeType == "image/png";',
       '''    return mimeType == "image/jpeg" || mimeType == "image/png"
            || mimeType == "image/webp" || mimeType == "image/bmp"
            || mimeType == "image/tiff" || mimeType == "image/avif";''')
change(folder, '    appearance.send("setWallpaper", file->path);',
       '''    if (::access(file->path.c_str(), R_OK) != 0
        || !appearance.send("setWallpaper", file->path)
        || !appearance.send("setBackgroundType", int32_t(0)))
        notification.emit(tr("Could not set the wallpaper. Check the image and wallpaper settings."));''')

# A minimal Debian guest may not ship xdg-open. Unknown local files
# should offer the same native picker as Open With > Other.
change(folder, '        launcher::startCommand({"xdg-open", file->url});',
       '''        if (file->isLocalFile() && m_host)
            m_host->showOpenWith(file->url);
        else
            launcher::startCommand({"xdg-open", file->url});''')

# Hidden and D-Bus-only .desktop entries can have no Exec command.
# Never index an empty argument list in the detached-launch fallback.
change("core/launcher.cpp", '    const auto reply = runtime().call("launchCommand", appId, command, workingDirectory, token);',
       '''    if (command.empty() || command.front().empty())
        return false;
    const auto reply = runtime().call("launchCommand", appId, command, workingDirectory, token);''')
