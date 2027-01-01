// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-controls-css.h"
#include <gtk/gtk.h>
#include <cstdio>

int main()
{
    const auto css = cutefish::decoration::controlStyles("/tmp/controls", [](auto&, auto&, auto&) {
        return true;
    });
    g_autoptr(GtkCssProvider) provider = gtk_css_provider_new();
    g_autoptr(GError) error = nullptr;
    if (css.empty() || !gtk_css_provider_load_from_data(provider, css.c_str(), -1, &error)) {
        std::fprintf(stderr, "Cannot parse Cutefish buttons: %s\n", error ? error->message : "empty stylesheet");
        return 1;
    }
    return 0;
}
