// SPDX-License-Identifier: GPL-3.0-or-later
// GTK 3 module for the nested Cutefish desktop. The Vala Panel parser owns
// action names, accelerators, radio groups and submenu signals.
#include <gtk/gtk.h>
#include <gdk/gdkwayland.h>
#include <gdk/gdkx.h>
#include <appmenu-gtk-parser.h>
#include <wayland-client.h>
#include "gtk-shell-client.h"
#include "cutefish-gtk3-controls.h"
#include <unistd.h>

#define REGISTRAR "com.canonical.AppMenu.Registrar"
#define KEY "luminux-gtk-menu"
#define POLICY "luminux-menus"

// Explicit test diagnostics only. No application names, labels or paths.
static void trace_stage(const char *stage)
{
    if (g_getenv("LUMINUX_MENU_TRACE"))
        g_printerr("luminux-gtk3: %s\n", stage);
}

typedef struct {
    GtkWidget *bar;
    GtkWidget *window;
    UnityGtkMenuShell *model;
    UnityGtkActionGroup *actions;
    GDBusConnection *bus;
    struct gtk_surface1 *surface;
    GdkWindow *xwindow;
    gboolean added_bus_name;
    char *path, *report;
    guint model_id, actions_id, control_id, timer;
    gboolean hidden, no_show_all, activated;
} Export;

static struct gtk_shell1 *shell;
static gboolean x11;
static struct wl_registry *registry;
static GDBusConnection *connection;
static GDBusNodeInfo *info;
static char *owner, *identity;
static guint next_id;
static GList *exports;
static guint filter_id;

static void report(Export *e, const char *result)
{
    trace_stage(result);
    if (e->report)
        g_file_set_contents(e->report, result, -1, NULL);
}

// org.gtk.Actions does not expose a caller in its activation callback.
// Restrict writes to our own paths to the current registrar connection.
// GDBus runs this filter on its worker, so it owns an immutable name copy.
static GDBusMessage *filter(GDBusConnection *bus, GDBusMessage *message,
                            gboolean incoming, gpointer expected)
{
    if (incoming && g_dbus_message_get_message_type(message) == G_DBUS_MESSAGE_TYPE_METHOD_CALL &&
        g_str_has_prefix(g_dbus_message_get_path(message), "/org/luminux/Menu/") &&
        (!g_strcmp0(g_dbus_message_get_member(message), "Activate") ||
         !g_strcmp0(g_dbus_message_get_member(message), "SetState")) &&
        g_strcmp0(g_dbus_message_get_sender(message), expected)) {
        if (!(g_dbus_message_get_flags(message) & G_DBUS_MESSAGE_FLAGS_NO_REPLY_EXPECTED)) {
            g_autoptr(GDBusMessage) reply = g_dbus_message_new_method_error_literal(
                message, "org.freedesktop.DBus.Error.AccessDenied", "Not the desktop menu importer");
            g_dbus_connection_send_message(bus, reply, G_DBUS_SEND_MESSAGE_FLAGS_NONE, NULL, NULL);
        }
        g_object_unref(message);
        return NULL;
    }
    return message;
}

typedef struct {
    GtkMenuItem *item;
    UnityGtkActionGroup *group;
} Activation;

static void free_activation(gpointer data)
{
    Activation *a = data;
    g_object_unref(a->item);
    g_object_unref(a->group);
    g_free(a);
}

static gboolean activate_idle(gpointer data)
{
    Activation *a = data;
    GtkWidget *widget = GTK_WIDGET(a->item);
    if (gtk_menu_item_get_submenu(a->item)) return G_SOURCE_REMOVE;
    // Resolve through GtkMenu attach widgets, including nested submenus.
    // Reject items disabled, reparented or detached since DBus dispatch.
    for (unsigned depth = 0; depth <= 16 && GTK_IS_MENU_ITEM(widget); ++depth) {
        if (!gtk_widget_get_visible(widget) || !gtk_widget_is_sensitive(widget) ||
            gtk_widget_in_destruction(widget)) break;
        GtkWidget *parent = gtk_widget_get_parent(widget);
        if (GTK_IS_MENU_BAR(parent)) {
            Export *e = g_object_get_data(G_OBJECT(parent), KEY);
            if (!owner || !e || !e->hidden || e->actions != a->group ||
                gtk_widget_get_visible(parent) || gtk_widget_get_toplevel(parent) != e->window ||
                !gtk_widget_get_mapped(e->window) || !gtk_widget_is_sensitive(e->window))
                break;
            GtkWidget *grab = gtk_grab_get_current();
            if (grab && gtk_widget_get_toplevel(grab) != e->window) break;
            g_object_ref(parent);
            gtk_menu_item_activate(a->item);
            // A command may have synchronously closed the document or
            // entered a nested GTK event loop. Check the generation again.
            e = g_object_get_data(G_OBJECT(parent), KEY);
            if (e && e->hidden && e->actions == a->group && !e->activated) {
                e->activated = TRUE;
                report(e, "activated");
            }
            g_object_unref(parent);
            break;
        }
        if (!GTK_IS_MENU(parent)) break;
        widget = gtk_menu_get_attach_widget(GTK_MENU(parent));
    }
    return G_SOURCE_REMOVE;
}

// Called only from the pinned parser's menu dispatch (cutefish-gtk3.py).
// Preserve its deferred GTK call so modal dialogs can run a nested loop.
void luminux_queue_activate(GtkMenuItem *item, UnityGtkActionGroup *group)
{
    if (!group) return;
    Activation *a = g_new(Activation, 1);
    a->item = g_object_ref(item);
    a->group = g_object_ref(group);
    gdk_threads_add_idle_full(G_PRIORITY_DEFAULT_IDLE, activate_idle, a, free_activation);
}

static void restore(Export *e)
{
    if (!e->hidden)
        return;
    e->hidden = FALSE;
    gtk_widget_set_no_show_all(e->bar, e->no_show_all);
    if (!gtk_widget_in_destruction(e->bar))
        gtk_widget_show(e->bar);
}

static gboolean timeout(gpointer data)
{
    Export *e = data;
    e->timer = 0;
    report(e, "timeout");
    return G_SOURCE_REMOVE;
}

static void control(GDBusConnection *bus, const gchar *sender, const gchar *path,
                    const gchar *iface, const gchar *method, GVariant *args,
                    GDBusMethodInvocation *reply, gpointer data)
{
    Export *e = data;
    // Only the connection owning the existing Cutefish registrar can
    // acknowledge import. Discovery or export alone never hides a widget.
    if (!owner || g_strcmp0(owner, sender) || e->bus != bus ||
        g_strcmp0(e->path, path) || gtk_widget_get_toplevel(e->bar) != e->window) {
        g_dbus_method_invocation_return_error(reply, G_DBUS_ERROR, G_DBUS_ERROR_ACCESS_DENIED, "Stale import");
        return;
    }
    g_clear_handle_id(&e->timer, g_source_remove);
    if (!strcmp(method, "Imported")) {
        if (!e->hidden && gtk_widget_get_visible(e->bar)) {
            e->no_show_all = gtk_widget_get_no_show_all(e->bar);
            e->hidden = TRUE;
            e->activated = FALSE;
            gtk_widget_set_no_show_all(e->bar, TRUE);
            gtk_widget_hide(e->bar);
            report(e, "imported");
        }
    } else {
        report(e, "withdrawn");
        restore(e);
    }
    g_dbus_method_invocation_return_value(reply, NULL);
}

static const GDBusInterfaceVTable callbacks = { .method_call = control };

// GTK on X11 advertises its GMenu and action group addresses as properties
// on the actual top-level XID. Leave any existing exporter in control.
static char *read_x_property(GdkWindow *window, const char *key)
{
    GdkAtom type;
    gint format, size;
    g_autofree guchar *bytes = NULL;
    if (!gdk_property_get(window, gdk_atom_intern(key, FALSE), GDK_NONE,
                          0, 4096, FALSE, &type, &format, &size, &bytes))
        return NULL;
    if (format != 8 || size <= 0 || !bytes || memchr(bytes, 0, size))
        return g_strdup(""); // unknown representation, do not overwrite
    return g_strndup((const char *)bytes, size);
}

static void set_x_property(GdkWindow *window, const char *key, const char *text)
{
    gdk_property_change(window, gdk_atom_intern(key, FALSE),
                        gdk_atom_intern_static_string("UTF8_STRING"), 8, GDK_PROP_MODE_REPLACE,
                        (const guchar *)text, strlen(text));
}

static gboolean publish_x_properties(Export *e, GdkWindow *window)
{
    const char *bus = g_dbus_connection_get_unique_name(e->bus);
    g_autofree char *existing = read_x_property(window, "_GTK_UNIQUE_BUS_NAME");
    if (!bus || (existing && strcmp(existing, bus))) return FALSE;
    const char *keys[] = {"_GTK_MENUBAR_OBJECT_PATH", "_GTK_APP_MENU_OBJECT_PATH",
                          "_UNITY_OBJECT_PATH", "_KDE_NET_WM_APPMENU_SERVICE_NAME",
                          "_KDE_NET_WM_APPMENU_OBJECT_PATH"};
    for (guint i = 0; i < G_N_ELEMENTS(keys); ++i) {
        g_autofree char *value = read_x_property(window, keys[i]);
        if (value) return FALSE;
    }
    e->xwindow = g_object_ref(window);
    e->added_bus_name = !existing;
    if (!existing) set_x_property(window, "_GTK_UNIQUE_BUS_NAME", bus);
    set_x_property(window, "_UNITY_OBJECT_PATH", e->path);
    set_x_property(window, "_GTK_MENUBAR_OBJECT_PATH", e->path);
    return TRUE;
}

static void clear_x_properties(Export *e)
{
    GdkWindow *window = e->xwindow;
    if (window && !gdk_window_is_destroyed(window)) {
        g_autofree char *path = read_x_property(window, "_GTK_MENUBAR_OBJECT_PATH");
        g_autofree char *unity = read_x_property(window, "_UNITY_OBJECT_PATH");
        g_autofree char *bus = read_x_property(window, "_GTK_UNIQUE_BUS_NAME");
        if (!g_strcmp0(path, e->path) && !g_strcmp0(unity, e->path) &&
            !g_strcmp0(bus, g_dbus_connection_get_unique_name(e->bus))) {
            gdk_property_delete(window, gdk_atom_intern_static_string("_GTK_MENUBAR_OBJECT_PATH"));
            gdk_property_delete(window, gdk_atom_intern_static_string("_UNITY_OBJECT_PATH"));
            if (e->added_bus_name)
                gdk_property_delete(window, gdk_atom_intern_static_string("_GTK_UNIQUE_BUS_NAME"));
        }
    }
    g_clear_object(&e->xwindow);
}

static void release(gpointer data)
{
    Export *e = data;
    exports = g_list_remove(exports, e);
    g_clear_handle_id(&e->timer, g_source_remove);
    if (e->surface) {
        gtk_surface1_set_dbus_properties(e->surface, NULL, NULL, NULL, NULL, NULL, NULL);
        gtk_surface1_destroy(e->surface);
    }
    clear_x_properties(e);
    if (e->control_id) g_dbus_connection_unregister_object(e->bus, e->control_id);
    if (e->model_id) g_dbus_connection_unexport_menu_model(e->bus, e->model_id);
    if (e->actions_id) g_dbus_connection_unexport_action_group(e->bus, e->actions_id);
    unity_gtk_action_group_disconnect_shell(e->actions, e->model);
    g_object_unref(e->actions);
    g_object_unref(e->model);
    g_object_unref(e->bus);
    g_free(e->report);
    g_free(e->path);
    g_free(e);
}

// GtkMenuItem asks its enclosing GtkMenu and finally the GtkMenuBar
// whether GTK may dispatch an accelerator. A hidden bar would normally
// fail the drawable check. Keep all native item and window checks, and
// bypass only that last requirement for our own acknowledged widget.
static gboolean can_activate(GtkWidget *bar, guint signal, gpointer unused)
{
    Export *e = g_object_get_data(G_OBJECT(bar), KEY);
    if (!e || !owner || !e->hidden || gtk_widget_get_visible(bar) ||
        gtk_widget_get_toplevel(bar) != e->window || !gtk_widget_is_sensitive(bar))
        return FALSE;
    GtkWidget *grab = gtk_grab_get_current();
    if (grab && gtk_widget_get_toplevel(grab) != e->window) return FALSE;
    return gtk_widget_can_activate_accel(e->window, signal);
}

static void detach(GtkWidget *bar, gpointer unused)
{
    Export *e = g_object_steal_data(G_OBJECT(bar), KEY);
    if (!e) return;
    g_signal_handlers_disconnect_by_func(bar, detach, NULL);
    g_signal_handlers_disconnect_by_func(bar, can_activate, NULL);
    if (e->hidden) {
        gtk_widget_set_no_show_all(bar, e->no_show_all);
        gtk_widget_set_visible(bar, TRUE);
    }
    release(e);
}

static void attach(GtkWidget *bar)
{
    if ((!shell && !x11) || !owner || !connection || !gtk_widget_get_mapped(bar) ||
        g_object_get_data(G_OBJECT(bar), KEY))
        return;
    GtkWidget *window = gtk_widget_get_toplevel(bar);
    if (!GTK_IS_WINDOW(window) || gtk_window_get_transient_for(GTK_WINDOW(window)) ||
        gtk_window_get_window_type(GTK_WINDOW(window)) != GTK_WINDOW_TOPLEVEL)
        return;
    trace_stage("mapped bar");
    GtkApplication *app = gtk_window_get_application(GTK_WINDOW(window));
    if (app && (gtk_application_get_menubar(app) || gtk_application_get_app_menu(app)))
    {
        trace_stage("existing GMenu");
        return; // native GMenu export wins
    }
    GdkWindow *gdk = gtk_widget_get_window(window);
    struct wl_surface *surface = NULL;
    if (x11) {
        if (!GDK_IS_X11_WINDOW(gdk)) return;
    } else if (!GDK_IS_WAYLAND_WINDOW(gdk) ||
               !(surface = gdk_wayland_window_get_wl_surface(gdk))) return;
    for (GList *it = exports; it; it = it->next)
        if (((Export *)it->data)->window == window) return;

    Export *e = g_new0(Export, 1);
    e->bar = bar;
    e->window = window;
    e->bus = g_object_ref(connection);
    e->path = g_strdup_printf("/org/luminux/Menu/%u", ++next_id);
    e->report = g_strdup_printf("%s/" POLICY "/%s-%d-%u.event",
                                g_get_user_runtime_dir(), identity, getpid(), next_id);
    e->model = unity_gtk_menu_shell_new(bar);
    e->actions = unity_gtk_action_group_new(NULL);
    unity_gtk_action_group_connect_shell(e->actions, e->model);
    e->control_id = g_dbus_connection_register_object(e->bus, e->path, info->interfaces[0],
                                                      &callbacks, e, NULL, NULL);
    e->actions_id = g_dbus_connection_export_action_group(e->bus, e->path, G_ACTION_GROUP(e->actions), NULL);
    e->model_id = g_dbus_connection_export_menu_model(e->bus, e->path, G_MENU_MODEL(e->model), NULL);
    if (!e->actions_id || !e->model_id || !e->control_id ||
        (x11 ? !publish_x_properties(e, gdk) :
               !(e->surface = gtk_shell1_get_gtk_surface(shell, surface)))) {
        report(e, "failed");
        release(e);
        return;
    }
    exports = g_list_prepend(exports, e);
    g_object_set_data_full(G_OBJECT(bar), KEY, e, release);
    g_signal_connect(bar, "unrealize", G_CALLBACK(detach), NULL);
    g_signal_connect(bar, "can-activate-accel", G_CALLBACK(can_activate), NULL);
    // A separate gtk_surface1 leaves GDK's own application identity intact.
    if (e->surface)
        gtk_surface1_set_dbus_properties(e->surface, NULL, NULL, e->path, NULL, NULL,
                                         g_dbus_connection_get_unique_name(e->bus));
    e->timer = g_timeout_add_seconds(5, timeout, e);
    report(e, "exporting");
}

static void visit(GtkWidget *widget, gpointer unused)
{
    if (GTK_IS_MENU_BAR(widget)) attach(widget);
    else if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), visit, NULL);
}

static void discover(void)
{
    if ((!shell && !x11) || !owner) return;
    GList *windows = gtk_window_list_toplevels();
    for (GList *it = windows; it; it = it->next)
        visit(it->data, NULL);
    g_list_free(windows);
}

static gboolean mapped(GSignalInvocationHint *hint, guint count, const GValue *args, gpointer unused)
{
    GtkWidget *widget = g_value_get_object(args);
    if (GTK_IS_MENU_BAR(widget)) attach(widget);
    return TRUE;
}

static void appeared(GDBusConnection *bus, const char *name, const char *sender, gpointer unused)
{
    trace_stage("registrar present");
    g_set_object(&connection, bus);
    g_free(owner);
    owner = g_strdup(sender);
    filter_id = g_dbus_connection_add_filter(bus, filter, g_strdup(sender), g_free);
    discover();
}

static void vanished(GDBusConnection *bus, const char *name, gpointer unused)
{
    g_clear_pointer(&owner, g_free);
    while (exports) {
        Export *e = exports->data;
        report(e, "withdrawn");
        detach(e->bar, NULL);
    }
    if (filter_id) {
        g_dbus_connection_remove_filter(connection, filter_id);
        filter_id = 0;
    }
    g_clear_object(&connection);
}

static void capabilities(void *data, struct gtk_shell1 *proxy, uint32_t flags)
{
    if (flags & 2) {
        trace_stage("shell capabilities");
        shell = proxy;
        discover();
    }
}
static const struct gtk_shell1_listener shell_listener = { capabilities };
static void global(void *data, struct wl_registry *reg, uint32_t id, const char *type, uint32_t version)
{
    if (!strcmp(type, gtk_shell1_interface.name)) {
        struct gtk_shell1 *proxy = wl_registry_bind(reg, id, &gtk_shell1_interface, 1);
        gtk_shell1_add_listener(proxy, &shell_listener, NULL);
    }
}
static void removed(void *data, struct wl_registry *reg, uint32_t id) {}
static const struct wl_registry_listener listeners = { global, removed };

// GTK 3.24 announces a server frame for windows without a title widget
// even when GtkWindow:decorated is false. GDK's Wayland implementation of
// set_decorations is empty. Keep intentionally frameless toplevels frameless
// through GDK's own protocol object, including changes after showing them.
static void sync_frameless(GtkWindow *window, GParamSpec *property, gpointer unused)
{
    GdkWindow *native = gtk_widget_get_window(GTK_WIDGET(window));
    if (!native || !GDK_IS_WAYLAND_WINDOW(native) || gdk_window_is_destroyed(native) ||
        gtk_window_get_titlebar(window))
        return;
    GdkDisplay *display = gdk_window_get_display(native);
    if (!g_object_get_data(G_OBJECT(display), "luminux-cutefish-display") ||
        !gdk_wayland_display_prefers_ssd(display))
        return;
    if (!gtk_window_get_decorated(window)) {
        trace_stage("frameless window requested");
        gdk_wayland_window_announce_csd(native);
        g_object_set_data(G_OBJECT(native), "luminux-frameless", GINT_TO_POINTER(1));
    } else if (g_object_steal_data(G_OBJECT(native), "luminux-frameless")) {
        // Restore only a suppression made on this exact GdkWindow.
        trace_stage("restored native frame");
        gdk_wayland_window_announce_ssd(native);
    } else
        return;
    // A changed decoration is applied at the next surface commit, even
    // when the window's content and size have not changed.
    if (gtk_widget_get_mapped(GTK_WIDGET(window)))
        gtk_widget_queue_draw(GTK_WIDGET(window));
}

static gboolean realized(GSignalInvocationHint *hint, guint count, const GValue *args, gpointer unused)
{
    GtkWidget *widget = g_value_get_object(args);
    if (!GTK_IS_WINDOW(widget) || gtk_window_get_window_type(GTK_WINDOW(widget)) != GTK_WINDOW_TOPLEVEL ||
        !g_object_get_data(G_OBJECT(gtk_widget_get_display(widget)), "luminux-cutefish-display"))
        return TRUE;
    if (!g_object_get_data(G_OBJECT(widget), "luminux-watch-decoration")) {
        g_signal_connect(widget, "notify::decorated", G_CALLBACK(sync_frameless), NULL);
        g_object_set_data(G_OBJECT(widget), "luminux-watch-decoration", GINT_TO_POINTER(1));
    }
    sync_frameless(GTK_WINDOW(widget), NULL, NULL);
    return TRUE;
}

G_MODULE_EXPORT void gtk_module_display_init(GdkDisplay *display)
{
    trace_stage("display init");
    const gboolean direct = !g_strcmp0(g_getenv("WAYLAND_DISPLAY"), "cutefish-0");
    // Firefox starts its Wayland proxy before opening the GDK display.
    // Use its saved compositor name for GTK decorations only. Do not
    // change the connection or attach a menu to a proxy-owned surface.
    if (g_strcmp0(g_getenv("XDG_CURRENT_DESKTOP"), "Cutefish") ||
        (!direct && g_strcmp0(g_getenv("WAYLAND_DISPLAY_COMPOSITOR"), "cutefish-0")))
        return;
    // Cutefish normally supplies these buttons via its login session's
    // GSettings keyfile. Our nested session keeps each user's backend.
    // Supply a complete default before browsers build their own tab strips,
    // independently of application menus. The layout is local to this
    // display. GTK still decides which actions each window supports.
    if (GDK_IS_WAYLAND_DISPLAY(display)) {
        static gulong frame_hook;
        g_object_set_data(G_OBJECT(display), "luminux-cutefish-display", GINT_TO_POINTER(1));
        if (!frame_hook) {
            // A module can load before the first widget is constructed.
            // GtkWidget class initialization registers the realize signal.
            gpointer widget_class = g_type_class_ref(GTK_TYPE_WIDGET);
            frame_hook = g_signal_add_emission_hook(g_signal_lookup("realize", GTK_TYPE_WIDGET),
                                                    0, realized, NULL, NULL);
            g_type_class_unref(widget_class);
        }
        GdkScreen *screen = gdk_display_get_default_screen(display);
        GtkSettings *settings = gtk_settings_get_for_screen(screen);
        const char *sheet = "/tmp/w/luminux-controls/current/gtk3.css";
        if (g_file_test(sheet, G_FILE_TEST_IS_REGULAR)) {
            g_autoptr(GtkCssProvider) provider = gtk_css_provider_new();
            g_autoptr(GError) error = NULL;
            g_autofree gchar *rules = NULL;
            if (g_file_get_contents(sheet, &rules, NULL, &error) &&
                gtk_css_provider_load_from_data(provider, rules, -1, &error)) {
                gtk_style_context_add_provider_for_screen(screen, GTK_STYLE_PROVIDER(provider),
                                                           GTK_STYLE_PROVIDER_PRIORITY_USER - 1);
                trace_stage("installed Cutefish title button theme");
            } else
                trace_stage(error ? error->message : "skipped incompatible title button theme");
        }
        if (settings) {
            g_autofree char *layout = NULL;
            g_object_get(settings, "gtk-decoration-layout", &layout, NULL);
            const char *buttons = luminux_title_layout(layout);
            if (buttons != layout) {
                g_object_set(settings, "gtk-decoration-layout", buttons, NULL);
                trace_stage("restored title buttons");
            }
        }
    }
    if (!direct || registry || x11 || (!GDK_IS_WAYLAND_DISPLAY(display) && !GDK_IS_X11_DISPLAY(display)) ||
        g_getenv("LUMINUX_MENU_DISABLE") || g_type_from_name("UnityGtkActionGroup"))
        return;
    g_autofree char *path = g_build_filename(g_get_user_runtime_dir(), POLICY, "policy", NULL);
    g_autoptr(GKeyFile) policy = g_key_file_new();
    if (!g_key_file_load_from_file(policy, path, G_KEY_FILE_NONE, NULL) ||
        !g_key_file_get_boolean(policy, "menus", "automatic", NULL))
        return;
    g_autofree char *exe = g_file_read_link("/proc/self/exe", NULL);
    g_autofree char *base = g_path_get_basename(exe ? exe : (g_get_prgname() ?: "unknown"));
    if (exe && !strcmp(base, "app")) {
        g_autofree char *dir = g_path_get_dirname(exe);
        g_autofree char *parent = g_path_get_dirname(dir);
        if (g_str_has_suffix(parent, "/luminux-store")) {
            g_free(base);
            base = g_path_get_basename(dir);
        }
    }
    identity = g_compute_checksum_for_string(G_CHECKSUM_SHA256, base, -1);
    if (g_key_file_has_key(policy, "disabled", identity, NULL)) return;
    if (g_get_prgname()) {
        g_autofree char *key = g_compute_checksum_for_string(G_CHECKSUM_SHA256, g_get_prgname(), -1);
        if (g_key_file_has_key(policy, "disabled", key, NULL)) return;
    }
    trace_stage("policy allows export");
    info = g_dbus_node_info_new_for_xml(
        "<node><interface name='org.luminux.Menu1'><method name='Imported'/>"
        "<method name='Withdrawn'/></interface></node>", NULL);
    x11 = GDK_IS_X11_DISPLAY(display);
    if (!x11) {
        registry = wl_display_get_registry(gdk_wayland_display_get_wl_display(display));
        wl_registry_add_listener(registry, &listeners, NULL);
    }
    g_signal_add_emission_hook(g_signal_lookup("map", GTK_TYPE_WIDGET), 0, mapped, NULL, NULL);
    g_bus_watch_name(G_BUS_TYPE_SESSION, REGISTRAR, G_BUS_NAME_WATCHER_FLAGS_NONE,
                     appeared, vanished, NULL, NULL);
}

G_MODULE_EXPORT void gtk_module_init(gint *argc, gchar ***argv) {}

// Emission hooks, registered types and the registrar watch outlive any
// individual GTK settings object, even when the settings owner restarts.
G_MODULE_EXPORT const char *g_module_check_init(GModule *module)
{
    g_module_make_resident(module);
    return NULL;
}
