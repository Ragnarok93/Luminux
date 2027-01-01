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
