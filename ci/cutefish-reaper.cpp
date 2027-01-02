// SPDX-License-Identifier: Zlib
// Luminux REAPER extension. Independent implementation for the public Linux
// REAPER 0x20e and SWELL 0x100 ABIs. See cutefish-reaper-notices.txt.
// No REAPER binary, SDK implementation or SWELL library is bundled here.
#include <gdk/gdkx.h>
#include <gio/gio.h>

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <unistd.h>
#include <utility>
#include <vector>

namespace {
using Handle = void *;
using Lookup = void *(*)(const char *);
using Proc = intptr_t (*)(Handle, unsigned, uintptr_t, intptr_t);
struct Host {
    int version;
    Handle main;
    int (*add)(const char *, void *);
    Lookup api;
};
struct Rect { int left, top, right, bottom; };
struct MenuInfo {
    unsigned size, mask, type, state, command;
    Handle submenu, checked, unchecked;
    uintptr_t data;
    char *text;
    int capacity;
    Handle bitmap;
};
static_assert(sizeof(MenuInfo) == 80 && sizeof(Rect) == 16);
struct Swell {
    Handle (*GetMenu)(Handle);
    int (*GetMenuItemCount)(Handle);
    signed char (*GetMenuItemInfo)(Handle, int, signed char, MenuInfo *);
    Handle (*SWELL_GetOSWindow)(Handle, const char *);
    bool (*IsWindow)(Handle);
    bool (*IsWindowEnabled)(Handle);
    Handle (*GetForegroundWindow)();
    int (*IsChild)(Handle, Handle);
    intptr_t (*GetWindowLong)(Handle, int);
    intptr_t (*SetWindowLong)(Handle, int, intptr_t);
    Proc SendMessage;
    signed char (*PostMessage)(Handle, unsigned, uintptr_t, intptr_t);
    signed char (*InvalidateRect)(Handle, const Rect *, int);
    int (*GetSystemMetrics)(int);

    bool load(Lookup lookup) {
        if (!lookup || uintptr_t(lookup(nullptr)) != 0x100)
            return false;
#define RESOLVE(name) if (!(name = reinterpret_cast<decltype(name)>(lookup(#name)))) return false
        RESOLVE(GetMenu);
        RESOLVE(GetMenuItemCount);
        RESOLVE(GetMenuItemInfo);
        RESOLVE(SWELL_GetOSWindow);
        RESOLVE(IsWindow);
        RESOLVE(IsWindowEnabled);
        RESOLVE(GetForegroundWindow);
        RESOLVE(IsChild);
        RESOLVE(GetWindowLong);
        RESOLVE(SetWindowLong);
        RESOLVE(SendMessage);
        RESOLVE(PostMessage);
        RESOLVE(InvalidateRect);
        RESOLVE(GetSystemMetrics);
#undef RESOLVE
        return true;
    }
} sw;

constexpr int wndProc = -4, menuMetric = 15, hitMenu = 5, hitClient = 1;
constexpr unsigned resize = 5, calc = 0x83, hitTest = 0x84, paint = 0x85,
                   command = 0x111, initPopup = 0x117;
constexpr unsigned separator = 0x800, radio = 0x200, checked = 8, disabled = 3;
constexpr int maxItems = 4096; // Cutefish DBusMenu importer limit, including the root.
constexpr char registrar[] = "com.canonical.AppMenu.Registrar";
constexpr char registrarPath[] = "/com/canonical/AppMenu/Registrar";
constexpr char controlPath[] = "/org/luminux/QtMenu";
constexpr char interfaces[] = R"XML(<node>
  <interface name="com.canonical.dbusmenu">
    <method name="GetLayout">
      <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
      <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
    <method name="Event">
      <arg type="i" direction="in"/><arg type="s" direction="in"/>
      <arg type="v" direction="in"/><arg type="u" direction="in"/>
    </method>
  </interface>
  <interface name="org.luminux.QtMenu1">
    <method name="Imported"><arg type="o" direction="in"/></method>
    <method name="Withdrawn"><arg type="o" direction="in"/></method>
  </interface>
</node>)XML";

bool trace, available;
std::string eventFile;
void report(const char *state) {
    if (!eventFile.empty()) {
        // The Settings receipt contains no menu labels, filenames or action IDs.
        auto value = std::string("reaper-") + state;
        g_file_set_contents(eventFile.c_str(), value.c_str(), value.size(), nullptr);
    }
    if (trace) {
        g_file_set_contents("/tmp/reaper-menu.status", state, -1, nullptr);
        std::fprintf(stderr, "luminux-reaper %s\n", state);
    }
}

Handle mainWindow;
GdkWindow *window() {
    if (!mainWindow || !sw.IsWindow(mainWindow))
        return nullptr;
    auto *w = static_cast<GdkWindow *>(sw.SWELL_GetOSWindow(mainWindow, "GdkWindow"));
    return w && GDK_IS_X11_WINDOW(w) && !gdk_window_is_destroyed(w) ? w : nullptr;
}

// SWELL draws its menu in the non-client area. Leave GetMenu(), keyboard
// navigation and REAPER's ownership of HMENU intact, including on reload.
Proc previous;
bool hidden;
intptr_t frame(Handle wnd, unsigned msg, uintptr_t w, intptr_t l) {
    if ((msg != paint && msg != calc && msg != hitTest) ||
        !hidden || wnd != mainWindow || !sw.GetMenu(wnd))
        return previous(wnd, msg, w, l);
    if (msg == paint)
        return 0;
    if (msg == calc && l) {
        auto *rect = reinterpret_cast<Rect *>(l);
        int top = rect->top;
        intptr_t result = previous(wnd, msg, w, l);
        if (rect->top - top == sw.GetSystemMetrics(menuMetric))
            rect->top = top;
        return result;
    }
    intptr_t result = previous(wnd, msg, w, l);
    return msg == hitTest && result == hitMenu ? hitClient : result;
}

void localBar(bool show) {
    if (show == !hidden)
        return;
    auto *win = window();
    if (!show) {
        if (!win)
            return;
        // SWELL passes NCCALCSIZE_PARAMS with the proposed client rect first.
        struct { Rect proposed, prior, client; void *position; } bounds{};
        bounds.proposed = {0, 0, 800, 600};
        int height = sw.GetSystemMetrics(menuMetric);
        sw.SendMessage(mainWindow, calc, 0, reinterpret_cast<intptr_t>(&bounds));
        if (height <= 0 || bounds.proposed.top != height)
            return;
        if (!previous) {
            auto proc = sw.GetWindowLong(mainWindow, wndProc);
            if (!proc)
                return;
            previous = reinterpret_cast<Proc>(proc);
            sw.SetWindowLong(mainWindow, wndProc, reinterpret_cast<intptr_t>(frame));
        }
    }
    hidden = !show;
    if (show && previous && mainWindow && sw.IsWindow(mainWindow) &&
        sw.GetWindowLong(mainWindow, wndProc) == reinterpret_cast<intptr_t>(frame)) {
        sw.SetWindowLong(mainWindow, wndProc, reinterpret_cast<intptr_t>(previous));
        previous = nullptr;
    }
    if (win) {
        bool maximized = gdk_window_get_state(win) & GDK_WINDOW_STATE_MAXIMIZED;
        sw.SendMessage(mainWindow, resize, maximized ? 2 : 0, 0);
        sw.InvalidateRect(mainWindow, nullptr, 1);
    }
    report(show ? "restored" : "hidden");
}

struct Item {
    unsigned type = 0, state = 0, action = 0;
    Handle popup = nullptr;
    std::string label, keys;

    bool same(const Item &other) const {
        return action == other.action && type == other.type && popup == other.popup &&
               label == other.label && keys == other.keys;
    }
};

bool read(Handle menu, int pos, Item &item) {
    char text[4096]{};
    MenuInfo info{};
    info.size = sizeof(info);
    info.mask = 1 | 2 | 4 | 8; // MIIM_ID, MIIM_STATE, MIIM_TYPE, MIIM_SUBMENU
    info.text = text;
    info.capacity = sizeof(text);
    if (!sw.GetMenuItemInfo(menu, pos, 1, &info) || (info.type & ~(separator | radio)) ||
        !g_utf8_validate(text, -1, nullptr))
        return false;
    item.type = info.type;
    item.state = info.state;
    item.action = info.command;
    item.popup = info.submenu;
    // SWELL uses a single '&' for an access key and '&&' for literal '&'.
    for (const char *p = text; *p; ++p) {
        if (*p == '\t') {
            item.keys = p + 1;
            break;
        }
        if (*p != '&' || p[1] == '&') {
            item.label += *p;
            if (*p == '&')
                ++p;
        }
    }
    return true;
}

struct Node {
    Item item;
    int parent = -1, pos = -1;
    std::vector<int> children;
};
std::map<int, Node> tree;
int nextId;
unsigned revision;
gint64 retryAt;
guint xid;
std::string path, owner;
GDBusConnection *bus;
GDBusNodeInfo *metadata;
guint watch, timer, menuId, controlId;

// Re-read from the attached menu on every traversal. Never dereference a
// cached handle after another extension has replaced a dynamic submenu.
bool valid(int id, bool requireEnabled = false, int depth = 0) {
    auto it = tree.find(id);
    if (depth >= 64 || it == tree.end() || !mainWindow || !sw.IsWindow(mainWindow))
        return false;
    const auto &row = it->second;
    if (!id)
        return sw.GetMenu(mainWindow) == row.item.popup;
    Item live;
    return valid(row.parent, requireEnabled, depth + 1) &&
           read(tree.at(row.parent).item.popup, row.pos, live) && live.same(row.item) &&
           (!requireEnabled || !(live.state & disabled));
}

void discard(int id) {
    for (int child : tree.at(id).children)
        discard(child);
    tree.erase(id);
}

bool populate(int id, bool &changed) {
    if (!valid(id))
        return false;
    auto &row = tree.at(id);
    if (!row.item.popup)
        return false;
    int count = sw.GetMenuItemCount(row.item.popup);
    if (count < 0 || count >= maxItems)
        return false;
    std::vector<Item> snapshot(count);
    bool replace = size_t(count) != row.children.size();
    for (int i = 0; i < count; ++i) {
        auto &item = snapshot[i];
        if (!read(row.item.popup, i, item))
            return false;
        if (!replace) {
            const auto &old = tree.at(row.children[i]).item;
            // Cutefish reads toggle-type only when a new id is created.
            replace = !item.same(old) || ((old.state ^ item.state) & checked);
        }
    }
    if (replace) {
        for (int child : row.children)
            discard(child);
        row.children.clear();
        if (tree.size() + count > maxItems || nextId > INT32_MAX - count)
            return false;
        for (int i = 0; i < count; ++i) {
            auto &child = tree[++nextId];
            child.parent = id;
            child.pos = i;
            row.children.push_back(nextId);
        }
    }
    changed = replace;
    for (int i = 0; i < count; ++i) {
        auto &child = tree.at(row.children[i]);
        changed |= child.item.state != snapshot[i].state;
        child.item = std::move(snapshot[i]);
    }
    if (changed)
        ++revision;
    return true;
}

void shortcut(GVariantBuilder &properties, const std::string &keys) {
    if (keys.empty())
        return;
    std::vector<const char *> parts;
    size_t pos = 0;
    for (;;) {
        size_t end = keys.find('+', pos);
        if (end == pos || end == std::string::npos)
            break;
        auto modifier = keys.substr(pos, end - pos);
        if (modifier == "Ctrl") parts.push_back("Control");
        else if (modifier == "Shift") parts.push_back("Shift");
        else if (modifier == "Alt") parts.push_back("Alt");
        else if (modifier == "Win") parts.push_back("Super");
        else break;
        pos = end + 1;
    }
    parts.push_back(keys.c_str() + pos);
    GVariantBuilder shortcuts;
    g_variant_builder_init(&shortcuts, G_VARIANT_TYPE("aas"));
    g_variant_builder_add_value(&shortcuts, g_variant_new_strv(parts.data(), parts.size()));
    g_variant_builder_add(&properties, "{sv}", "shortcut", g_variant_builder_end(&shortcuts));
}

// Cutefish requests exactly one level with GetLayout, then AboutToShow
// before every submenu, including a recursive prefetch for key equivalents.
GVariant *layout(int id, bool descend) {
    const auto &row = tree.at(id);
    const Item &item = row.item;
    GVariantBuilder props, children;
    g_variant_builder_init(&props, G_VARIANT_TYPE_VARDICT);
    g_variant_builder_init(&children, G_VARIANT_TYPE("av"));
    auto string = [&](const char *key, const char *value) {
        g_variant_builder_add(&props, "{sv}", key, g_variant_new_string(value));
    };
    if (item.type & separator) {
        string("type", "separator");
    } else {
        std::string label;
        for (char c : item.label) {
            if (c == '_')
                label += '_'; // DBusMenu mnemonic escape
            label += c;
        }
        string("label", label.c_str());
        if (item.popup)
            string("children-display", "submenu");
        if (item.state & disabled)
            g_variant_builder_add(&props, "{sv}", "enabled", g_variant_new_boolean(false));
        if ((item.type & radio) || (item.state & checked)) {
            string("toggle-type", (item.type & radio) ? "radio" : "checkmark");
            g_variant_builder_add(&props, "{sv}", "toggle-state",
                                  g_variant_new_int32(bool(item.state & checked)));
        }
        shortcut(props, item.keys);
    }
    if (descend)
        for (int child : row.children)
            g_variant_builder_add(&children, "v", layout(child, false));
    return g_variant_new("(ia{sv}av)", id, &props, &children);
}

void unlinkMenu() {
    if (menuId) {
        if (!g_dbus_connection_is_closed(bus))
            g_dbus_connection_call(bus, owner.c_str(), registrarPath, registrar, "UnregisterWindow",
                                   g_variant_new("(u)", xid), nullptr, G_DBUS_CALL_FLAGS_NONE,
                                   1000, nullptr, nullptr, nullptr);
        g_dbus_connection_unregister_object(bus, menuId);
        menuId = 0;
    }
    path.clear();
    tree.clear();
    xid = 0;
    localBar(true);
}

void withdraw(const char *reason) {
    unlinkMenu();
    retryAt = g_get_monotonic_time() + 30 * G_USEC_PER_SEC;
    report(reason);
}

void dispatch(GDBusConnection *, const char *sender, const char *object, const char *,
              const char *method, GVariant *params, GDBusMethodInvocation *call, gpointer) {
    // Only the unique owner of Cutefish's registrar may acknowledge the
    // import, see potentially private document names, or invoke an action.
    GdkWindow *w = window();
    if (!menuId || !sender || owner != sender || !w || xid != gdk_x11_window_get_xid(w)) {
        g_dbus_method_invocation_return_error_literal(call, G_DBUS_ERROR, G_DBUS_ERROR_ACCESS_DENIED,
                                                      "No matching importer or window");
        return;
    }
    if (!std::strcmp(object, controlPath)) {
        const char *requested;
        g_variant_get(params, "(&o)", &requested);
        if (path == requested && valid(0)) {
            bool imported = !std::strcmp(method, "Imported");
            localBar(!imported);
            if (imported && !hidden)
                withdraw("unsupported-frame");
        }
        g_dbus_method_invocation_return_value(call, nullptr);
        return;
    }

    int id;
    g_variant_get_child(params, 0, "i", &id);
    if (object != path || !valid(id)) {
        g_dbus_method_invocation_return_error_literal(call, G_DBUS_ERROR, G_DBUS_ERROR_INVALID_ARGS,
                                                      "Obsolete menu");
        return;
    }
    if (!std::strcmp(method, "AboutToShow")) {
        Handle popup = tree.at(id).item.popup;
        if (id && popup && sw.IsWindowEnabled(mainWindow))
            sw.SendMessage(mainWindow, initPopup, uintptr_t(popup), 0);
        bool changed = false;
        if (popup && !populate(id, changed)) {
            g_dbus_method_invocation_return_error_literal(call, G_DBUS_ERROR, G_DBUS_ERROR_FAILED,
                                                          "Menu changed during preparation");
            withdraw("unsupported-menu");
            return;
        }
        g_dbus_method_invocation_return_value(call, g_variant_new("(b)", changed));
    } else if (!std::strcmp(method, "GetLayout")) {
        if (trace && tree.at(id).parent == 0) {
            auto &row = tree.at(id);
            std::fprintf(stderr, "luminux-reaper %s items=%zu\n", row.item.label.c_str(), row.children.size());
            if (row.item.label == "File") {
                std::string rows;
                for (int child : row.children)
                    rows += tree.at(child).item.label + "\n";
                g_file_set_contents("/tmp/reaper-menu.rows", rows.c_str(), rows.size(), nullptr);
            }
        }
        g_dbus_method_invocation_return_value(call,
            g_variant_new("(u@(ia{sv}av))", revision, layout(id, true)));
    } else {
        const char *event;
        g_variant_get_child(params, 1, "&s", &event);
        const auto &item = tree.at(id).item;
        if (!std::strcmp(event, "clicked") && hidden && !item.popup && !(item.type & separator) &&
            item.action && item.action <= INT32_MAX && sw.IsWindowEnabled(mainWindow) && valid(id, true)) {
            Handle focus = sw.GetForegroundWindow();
            // Cutefish checked the exact focused XWayland surface on release.
            // Reject a SWELL modal or sibling that gained focus in transit.
            if ((!focus || focus == mainWindow || sw.IsChild(mainWindow, focus)) &&
                sw.PostMessage(mainWindow, command, item.action, 0)) {
                if (trace)
                    g_file_set_contents("/tmp/reaper-menu.activated", item.label.c_str(), -1, nullptr);
                report("activated");
            }
        }
        g_dbus_method_invocation_return_value(call, nullptr);
    }
}

const GDBusInterfaceVTable vtable{dispatch, nullptr, nullptr, {}};

// SWELL has no signal for replacing the entire menu. Poll only the small
// top-level list. Submenus are read on demand, never on an audio thread.
gboolean refresh(gpointer) {
    if (g_get_monotonic_time() < retryAt)
        return G_SOURCE_CONTINUE;
    GdkWindow *win = window();
    guint id = win ? gdk_x11_window_get_xid(win) : 0;
    Handle root = id ? sw.GetMenu(mainWindow) : nullptr;
    bool changed = false;
    if (menuId && id == xid && root && populate(0, changed) && !changed)
        return G_SOURCE_CONTINUE;
    unlinkMenu();
    if (!controlId || !root || !sw.IsWindowEnabled(mainWindow))
        return G_SOURCE_CONTINUE;
    tree[0].item.popup = root;
    if (!populate(0, changed) || tree.at(0).children.empty())
        return G_SOURCE_CONTINUE;
    xid = id;
    path = "/MenuBar/REAPER_" + std::to_string(xid) + "_" + std::to_string(revision);
    menuId = g_dbus_connection_register_object(bus, path.c_str(), metadata->interfaces[0],
                                                &vtable, nullptr, nullptr, nullptr);
    if (menuId) {
        g_dbus_connection_call(bus, owner.c_str(), registrarPath, registrar, "RegisterWindow",
                               g_variant_new("(uo)", xid, path.c_str()), nullptr,
                               G_DBUS_CALL_FLAGS_NONE, 2000, nullptr, nullptr, nullptr);
        report("exported");
    }
    return G_SOURCE_CONTINUE;
}

void detach(GDBusConnection *, const char *, gpointer) {
    if (timer)
        g_source_remove(std::exchange(timer, 0u));
    unlinkMenu();
    if (controlId)
        g_dbus_connection_unregister_object(bus, std::exchange(controlId, 0u));
    g_clear_object(&bus);
    owner.clear();
}

void attach(GDBusConnection *connection, const char *, const char *name, gpointer) {
    detach(nullptr, nullptr, nullptr);
    retryAt = 0;
    bus = G_DBUS_CONNECTION(g_object_ref(connection));
    owner = name;
    controlId = g_dbus_connection_register_object(bus, controlPath, metadata->interfaces[1],
                                                  &vtable, nullptr, nullptr, nullptr);
    if (controlId) {
        report("watching");
        timer = g_timeout_add(750, refresh, nullptr);
    }
}
} // namespace

extern "C" __attribute__((visibility("default")))
int SWELL_dllMain(void *, unsigned reason, void *lookup) {
    if (reason == 1)
        available = !g_strcmp0(g_getenv("LUMINUX_REAPER_MENU"), "1") &&
                    sw.load(reinterpret_cast<Lookup>(lookup));
    return 1;
}

extern "C" __attribute__((visibility("default")))
int ReaperPluginEntry(void *, Host *host) {
    if (!host) {
        eventFile.clear(); // retain the last observation across clean exits
        if (watch)
            g_bus_unwatch_name(std::exchange(watch, 0u));
        detach(nullptr, nullptr, nullptr);
        g_clear_pointer(&metadata, g_dbus_node_info_unref);
        mainWindow = nullptr;
        return 0;
    }
    if (g_strcmp0(g_getenv("LUMINUX_REAPER_MENU"), "1"))
        return 0;
    trace = !g_strcmp0(g_getenv("LUMINUX_MENU_TRACE"), "1");
    if (auto *runtime = g_getenv("XDG_RUNTIME_DIR"); runtime && g_path_is_absolute(runtime)) {
        auto *key = g_compute_checksum_for_string(G_CHECKSUM_SHA256, "reaper", -1);
        eventFile = std::string(runtime) + "/luminux-menus/" + key + "-" + std::to_string(getpid()) + "-0.event";
        g_free(key);
    }
    if (!available || host->version != 0x20e || !host->main) {
        report("unsupported-host");
        return 0;
    }
    mainWindow = host->main;
    metadata = g_dbus_node_info_new_for_xml(interfaces, nullptr);
    if (!metadata)
        return 0;
    report("loaded");
    watch = g_bus_watch_name(G_BUS_TYPE_SESSION, registrar, G_BUS_NAME_WATCHER_FLAGS_NONE,
                             attach, detach, nullptr, nullptr);
    return 1;
}
