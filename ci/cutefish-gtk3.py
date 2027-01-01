#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind the 26.12 parser's one GTK idle dispatch to its original action group."""
from hashlib import sha256
from pathlib import Path
import sys

# rilian-la-te/vala-panel-appmenu 34d3989de4ea9f24624d5f7634693f1d80da3ba1
# LGPL-3.0-only. Work only on the throwaway build tree.
path = Path(sys.argv[1]) / "unity-gtk-menu-shell.c"
data = path.read_bytes()
if sha256(data).hexdigest() != "d46f0e1f418349b7d13b97015fd6316a7b35e274bbb450486aa055e4fd312619":
    raise SystemExit("Unrecognized GTK parser. Check idle dispatch before updating the pin.")
text = data.decode()
start = text.index("static gboolean gtk_menu_item_handle_idle_activate(")
end = text.index("\n}", start) + 2
text = (text[:start] + "void luminux_queue_activate(GtkMenuItem *, UnityGtkActionGroup *) G_GNUC_INTERNAL;"
        + text[end:])
start = text.index("gdk_threads_add_idle_full(G_PRIORITY_DEFAULT_IDLE,", text.index("void unity_gtk_menu_shell_activate_item("))
end = text.index(");", start) + 2
text = text[:start] + "luminux_queue_activate(item->menu_item, shell->action_group);" + text[end:]
path.write_text(text)

# Upstream LP #1208019 refreshes *every* submenu header when it is first
# opened. GMenuExporter assigns a new group to that replacement even if
# the accelerator is identical. This can tear down the popup under the
# pointer. Preserve the workaround only for a changed private accel label.
# Real notify::accel-path and accel-closures-changed are handled separately.
path = path.with_name("unity-gtk-menu-item.c")
data = path.read_bytes()
if sha256(data).hexdigest() != "8b8485d6103b2eaac904d2c70ce7d7ac45cb574429dc9082930f92f45e6270e5":
    raise SystemExit("Unrecognized GTK menu item. Check accelerator refresh before updating the pin.")
text = data.decode()
start = text.index("static gboolean on_submenu_show_refresh_accels_idle")
text = text[:start] + """
static gchar *luminux_private_accel(GtkMenuItem *menu_item)
{
    GtkLabel *label = gtk_menu_item_get_nth_label(menu_item, 0);
    guint key = 0;
    GdkModifierType mods = 0;
    if (GTK_IS_ACCEL_LABEL(label))
        gtk_accel_label_get_accel(GTK_ACCEL_LABEL(label), &key, &mods);
    return key ? gtk_accelerator_name(key, mods) : NULL;
}

""" + text[start:]
text = text.replace('if (item && item->parent_shell)\n\t\tunity_gtk_menu_shell_handle_item_notify(item->parent_shell, item, "accel-path");',
    '''if (item && item->parent_shell && item->menu_item) {
        g_autofree gchar *now = luminux_private_accel(item->menu_item);
        const gchar *was = g_object_get_data(G_OBJECT(item), "luminux-private-accel");
        if (g_strcmp0(now, was))
            unity_gtk_menu_shell_handle_item_notify(item->parent_shell, item, "accel-path");
        g_object_set_data(G_OBJECT(item), "luminux-private-accel", NULL);
    }''', 1)
text = text.replace("g_signal_connect_object(submenu,", '''g_object_set_data_full(G_OBJECT(item), "luminux-private-accel",
                    luminux_private_accel(menu_item), g_free);
                g_signal_connect_object(submenu,''', 1)
assert text.count('"luminux-private-accel"') == 3
path.write_text(text)
