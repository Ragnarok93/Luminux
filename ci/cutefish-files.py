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

# Android is the desktop's optional share, separate from the document
# exchange in ~/Android. Treat its root like Home for navigation, rename,
# move and trash protection. Never create the mount point from Files.
change("core/standardfolders.h", "namespace fm {", '''namespace fm {

inline constexpr char kAndroidStorage[] = "/mnt/Android";''')
change("core/standardfolders.cpp", '            {"/Applications",',
       '''            {kAndroidStorage, {trNoop("Android"), "phone"}},
            {"/Applications",''')
change("core/standardfolders.cpp", "    if (!isStandardFolder(sourcePath))",
       '''    if (cleanPath(sourcePath) == kAndroidStorage)
        return false;
    if (!isStandardFolder(sourcePath))''')
change("model/pathbarmodel.cpp", '        if (home != "/" && directory == home) {',
       '''        if (directory == kAndroidStorage) {
            crumbs.push_back({standardFolderName(directory), directory});
            break;
        }
        if (home != "/" && directory == home) {''')

model = "model/places.cpp"
change(model, "#include <algorithm>", "#include <algorithm>\n#include <cstdlib>\n#include <string_view>")
change(model, '    place.iconName = icon.empty() ? "folder" : icon;',
       '''    place.iconName = path == kAndroidStorage ? standardFolderIconName(path)
                                              : icon.empty() ? "folder" : icon;''')
change("model/places.h", "    int favoriteCount() const;", '''    int favoriteCount() const;
    bool checkStorage(const std::string& path, bool explain = true);''')
change(model, "void PlacesModel::requestSetup(int row)", '''bool PlacesModel::checkStorage(const std::string& path, bool explain)
{
    if (path != kAndroidStorage && !path.starts_with(std::string(kAndroidStorage) + '/'))
        return true;
    const char* shared = std::getenv("LUMINUX_ANDROID_STORAGE");
    if (shared && std::string_view(shared) == "1" && isDirectory(kAndroidStorage)
        && ::access(kAndroidStorage, R_OK | X_OK) == 0)
        return true;
    if (explain)
        deviceOperationFailed.emit(tr("In Luminux, open Storage settings → Android files. "
                                      "Allow All files access, turn on Share with this desktop, "
                                      "then restart with Trust this Cutefish desktop enabled."));
    return false;
}

void PlacesModel::requestSetup(int row)''')
change(model, "        if (moving && !files::canMoveStandardFolderTo(",
       '''        if (moving && cleanPath(*local) == kAndroidStorage)
            return false;
        if (moving && !files::canMoveStandardFolderTo(''')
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
    // Upgrade even a previously customized sidebar, preserving every
    // existing pin's position. Once edited, honor moves and removal.
    if (!settings.boolValue("Sidebar/luminuxAndroid") && !seen.contains(kAndroidStorage))
        pins.push_back(folderPlace(kAndroidStorage));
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
    settings.setValue("Sidebar/luminuxAndroid", true);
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
change(sidebar, "        else if (m_sidebar->onClicked)",
       "        else if (m_sidebar->onClicked && places.checkStorage(place.path()))")
for action in ("onOpenInNewTab", "onOpenInNewWindow"):
    change(sidebar, f"            if (m_sidebar->{action})",
           f"            if (m_sidebar->{action} && m_sidebar->places().checkStorage(target))")
change(sidebar, "                    if (m_drop->local())",
       '''                    if (!places.checkStorage(places.at(row).path(), false))
                        m_dropAnswer = ui::NoAction;
                    else if (m_drop->local())''')
change("chooser/chooserwindow.cpp", '''        else
            m_chooser.navigate(place.path());''', '''        else if (m_places.checkStorage(place.path()))
            m_chooser.navigate(place.path());''')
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

# Files may be started before the client probes finish. Apply the result
# at dispatch, including direct Reef, URI and terminal launches. The panel
# session has no client wrapper. Preserve the runtime token and app ID.
change("core/launcher.cpp", "static bool startCommandWithToken(const std::vector<std::string>& command,",
       "static bool startCommandWithToken(std::vector<std::string> command,")
change("core/launcher.cpp", '    const auto reply = runtime().call("launchCommand", appId, command, workingDirectory, token);',
       '''    if (command.empty() || command.front().empty())
        return false;
    if (::access("/tmp/luminux-client-env", X_OK) == 0)
        command.insert(command.begin(), "/tmp/luminux-client-env");
    const auto reply = runtime().call("launchCommand", appId, command, workingDirectory, token);''')

# The guest has no system mount service. Both an explicit Files request
# and a selection in a browser or desktop window must reach the same
# unprivileged importer. Keep the original path as one argument, including
# when the filename contains spaces or shell metacharacters.
launcher = "core/launcher.cpp"
change("core/launcher.h", "bool launchFile(const std::string& path);",
       '''bool launchFile(const std::string& path);
bool openDocuments(const std::vector<std::string>& paths, bool choose = false);
bool openWithReef(const std::string& path, const std::string& mime,
                  const std::function<void(const std::string&)>& notify);''')
change(launcher, '#include "base/process.h"', '''#include "base/process.h"
#include "base/i18n.h"
#include "base/strings.h"''')
change(launcher, "bool launchFile(const std::string& path)", '''bool openDocuments(
        const std::vector<std::string>& paths, bool choose)
{
    if (paths.empty() || ::access("/tmp/luminux-defaults", X_OK) != 0)
        return false;
    std::vector<std::string> command{"/tmp/luminux-defaults", choose ? "--with" : "--open"};
    command.insert(command.end(), paths.begin(), paths.end());
    return startCommand(command);
}

bool openWithReef(
        const std::string& path, const std::string& mime,
        const std::function<void(const std::string&)>& notify)
{
    using cutefish::i18n::tr;
    if (!path.starts_with('/'))
        return false;
    const bool image = mime == "application/x-apple-diskimage"
            || base::strings::endsWith(path, ".dmg", base::strings::CaseSensitivity::Insensitive);
    if (!image && !path.ends_with(".app"))
        return false;

    struct stat info {};
    if (image) {
        const bool exists = ::stat(path.c_str(), &info) == 0;
        if (exists && S_ISDIR(info.st_mode))
            return false;
        if (!exists || !S_ISREG(info.st_mode) || ::access(path.c_str(), R_OK) != 0) {
            notify(tr("Cannot read this Mac disk image. Check the file and its permissions."));
            return true;
        }
    } else {
        // Debian's os-release does not enable the upstream bundle handler.
        // Check the bundle structure on Open, leaving ordinary directories
        // and the folder picker alone. Reef validates the actual executable.
        const std::string contents = path + "/Contents/";
        if (::stat((contents + "MacOS").c_str(), &info) != 0 || !S_ISDIR(info.st_mode)
            || ::stat((contents + "Info.plist").c_str(), &info) != 0 || !S_ISREG(info.st_mode)
            || info.st_size > 1024 * 1024 || !base::bundle::read(path, {}))
            return false;
    }
    const std::string reef = "/tmp/luminux-reef";
    if (::access(reef.c_str(), X_OK) != 0) {
        notify(tr("Reef launcher unavailable. Refresh Cutefish in Luminux and restart the desktop."));
        return true;
    }
    // startCommand itself only reports that a token request was queued.
    // Check the result when Files actually dispatches the launch.
    auto launch = [reef, path, notify](const std::string& token) {
        if (!startCommandWithToken({reef, path}, {}, "cutefish-reef", token))
            notify(tr("Could not start Reef. Check its installation in the App Store."));
    };
    if (s_tokenSource)
        s_tokenSource(launch);
    else
        launch({});
    return true;
}

bool launchFile(const std::string& path)''')

# Check before archive extraction (some images also match an archive MIME)
# and before folder navigation. Do not intercept Trash, remote URLs or
# explicit Open With selections.
source = (Path("src") / folder).read_text()
start = source.index("    if (!opensFoldersInWindows() && rows.size() == 1 && item(rows.front())->isDir)")
end = source.index("        if (opensFoldersInWindows() && file->isDir)", start)
change(folder, source[start:end], '''    std::vector<std::string> documents;
    for (const int row : rows) {
        const FileItemPtr file = item(row);
        if (file->isLocalFile() && launcher::openWithReef(file->path, file->mimeType,
                [this, alive = m_alive](const std::string& message) {
                    if (*alive)
                        notification.emit(message);
                }))
            continue;
        if (rows.size() == 1 && !opensFoldersInWindows() && file->isDir) {
            setUrl(file->url);
            return;
        }
''')
change(folder, '''        if (mimeType == "application/x-apple-diskimage" && file->isLocalFile() && !file->isDir) {
            mountDiskImage(file->path);
            continue;
        }
''', "")
source = (Path("src") / folder).read_text()
start = source.index("void FolderModel::mountDiskImage(")
end = source.index("void FolderModel::showOpenWithDialog()", start)
change(folder, source[start:end], "")
change("model/foldermodel.h", "    void mountDiskImage(const std::string& path);\n", "")

# Desktop icons and Files share this code. Keep the trust checks above it
# and send a whole selection together so like types need only one choice.
# Do not fall through to the first registry recommendation on a fresh Home.
source = (Path("src") / folder).read_text()
start = source.index("        std::string application = launcher::defaultApplication(mimeType);")
end = source.index("\n}\n\nvoid FolderModel::openBundle(", start)
change(folder, source[start:end], '''        if (file->isDir)
            openInNewWindow(file->url);
        else if (file->isLocalFile())
            documents.push_back(file->path);
        else
            launcher::startCommand({"xdg-open", file->url});
    }
    if (!documents.empty() && !launcher::openDocuments(documents) && m_host) {
        for (const auto& path : documents)
            m_host->showOpenWith(base::url::fromLocalFile(path));
    }''')
change("app/dialogs.cpp", '    auto dialog = std::make_unique<OpenWithDialog>(path, base::mime::typeForFile(path));',
       '''    if (path.starts_with('/') && launcher::openDocuments({path}, true))
        return;
    auto dialog = std::make_unique<OpenWithDialog>(path, base::mime::typeForFile(path));''')

# Extraction remains a deliberate action. Keep the local extractor and its
# password/cancellation UI available even without another archive utility.
change("views/foldermenu.cpp", '    item("compress", selection);',
       '''    if (selection && openWith.visible) {
        const auto selected = model.selectedRows();
        if (selected.size() == 1) {
            const auto file = model.item(selected.front());
            if (file->isLocalFile() && FolderModel::isArchiveFile(file->path)) {
                const size_t extract = menu->addItem(tr("Extract Here"),
                    [target = &model] { target->extractSelectedArchive(); });
                menu->setItemEnabled(extract, !model.archiveBusy());
            }
        }
    }
    item("compress", selection);''')
change(folder, "    return launcher::launchApplication(desktopFile, file->isLocalFile() ? file->path : file->url);",
       '''    if (isArchive(*file) && desktopFile.ends_with("/cutefish-filemanager.desktop"))
        return launcher::startCommand({"/tmp/cutefish-filemanager", "--extract", file->path});
    return launcher::launchApplication(desktopFile, file->isLocalFile() ? file->path : file->url);''')

application = "app/application.cpp"
source = (Path("src") / application).read_text()
start = source.index("        // A disk image mounts,")
end = source.index("        if (local && isCutefishSystem()", start)
change(application, source[start:end], "")
change(application, "        if (local && m_preview && isFontType(base::mime::typeForFile(*local))) {",
       '''        const auto mime = local ? base::mime::typeForFile(*local) : std::string();
        if (local && launcher::openWithReef(*local, mime, [](const std::string& message) {
                notifications::show("cutefish-filemanager", "drive-removable-media", message, 5000);
            }))
            continue;
        if (local && m_preview && isFontType(mime)) {''')

# Send distinct requests to the existing desktop daemon. Passing a file as
# an argument is a regular Open, while --select only reveals the selection
# and --extract is reserved for the explicit Files archive handler.
main = "app/main.cpp"
change(main, '    Open,\n    EmptyTrash,', '''    Open,
    Extract,
    Select,
    EmptyTrash,''')
change(main, '    parser.addOption({"daemon", "Keep running for the session"});',
       '''    parser.addOption({"daemon", "Keep running for the session"});
    parser.addOption({"extract", "Extract local archives beside their source"});
    parser.addOption({"select", "Show items in their containing folders"});''')
change(main, '                            : parser.isSet("move-to-trash") ? Request::MoveToTrash',
       '''                            : parser.isSet("move-to-trash") ? Request::MoveToTrash
                            : parser.isSet("select")        ? Request::Select
                            : parser.isSet("extract")       ? Request::Extract''')
change(main, '                              : request == Request::MoveToTrash ? "moveToTrash"',
       '''                              : request == Request::MoveToTrash ? "moveToTrash"
                              : request == Request::Extract     ? "extractArchives"
                              : request == Request::Select      ? "showItems"''')
change(main, '    else if (request == Request::Open)', '    else if (request != Request::EmptyTrash)')
change(main, '        else\n            application.openFiles(formatUriList(arguments));',
       '''        else if (request == Request::Select)
            application.showItems(formatUriList(arguments));
        else
            application.openFiles(formatUriList(arguments), request == Request::Extract);''')
change("app/application.h", '    void openFiles(const std::vector<std::string>& paths);',
       '    void openFiles(const std::vector<std::string>& paths, bool extract = false);')
change(application, '    m_fileManager->addMethod("emptyTrash", [this] { emptyTrash(); });',
       '''    m_fileManager->addMethod("emptyTrash", [this] { emptyTrash(); });
    m_fileManager->addMethod("extractArchives", [this](const std::vector<std::string>& paths) {
        openFiles(paths, true);
    });
    m_fileManager->addMethod("showItems", [this](const std::vector<std::string>& paths) {
        showItems(paths);
    });''')
change(application, '#include "base/url.h"', '''#include "base/url.h"
#include "base/i18n.h"
#include <sys/stat.h>''')
change(application, 'void Application::openFiles(const std::vector<std::string>& paths)\n{',
       '''void Application::openFiles(const std::vector<std::string>& paths, bool extract)
{
    std::vector<std::string> documents, reveal;''')
source = (Path("src") / application).read_text()
start = source.index('        if (local && FolderModel::isArchiveFile(*local)) {')
end = source.index('        if (local && isCutefishSystem()', start)
change(application, source[start:end], '')
change(application, '        if (local && launcher::openWithReef(*local, mime, [](const std::string& message) {',
       '''        if (extract) {
            if (!local || !FolderModel::isArchiveFile(*local)) {
                notifications::show("cutefish-filemanager", "package-x-generic",
                    cutefish::i18n::tr("Choose a supported local archive to extract."), 5000);
                continue;
            }
            FolderPage::Start start;
            start.url = FolderModel::resolve(parentPath(cleanPath(*local)));
            start.extract = *local;
            openFolderWindow(start, nullptr);
            continue;
        }
        if (local && launcher::openWithReef(*local, mime, [](const std::string& message) {''')
change(application, '''        openWindow(path);
    }
    if (!fonts.empty())''', '''        struct stat info {};
        if (local && ::stat(local->c_str(), &info) == 0 && S_ISREG(info.st_mode)) {
            // The dock also asks Files to show application entries. A
            // program passed on the command line must never start here.
            if (local->ends_with(".desktop") || mime == "application/x-desktop"
                || mime == "application/x-executable" || mime == "application/x-sharedlib"
                || mime == "application/x-iso9660-appimage" || mime == "application/vnd.appimage"
                || isFontType(mime))
                reveal.push_back(base::url::fromLocalFile(*local));
            else
                documents.push_back(*local);
            continue;
        }
        if (!local && (path.starts_with("https://") || path.starts_with("http://") || path.starts_with("mailto:"))) {
            documents.push_back(path);
            continue;
        }
        openWindow(path);
    }
    if (!documents.empty() && !launcher::openDocuments(documents))
        notifications::show("cutefish-filemanager", "dialog-warning",
                            cutefish::i18n::tr("Restart Cutefish to restore Default Apps."), 5000);
    if (!reveal.empty())
        showItems(reveal);
    if (!fonts.empty())''')
