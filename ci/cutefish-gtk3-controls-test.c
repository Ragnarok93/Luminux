// SPDX-License-Identifier: GPL-3.0-or-later
#include "cutefish-gtk3-controls.h"

int main(void)
{
    const char *incomplete[] = {
        NULL, "", "appmenu:close", "menu:close", "close:", "minimize,maximize:",
        "close,minimize:", ":maximize,close", "\"close,minimize,maximize:\"",
        "close:close,minimize,maximize", "close:minimize:maximize",
    };
    for (unsigned i = 0; i < G_N_ELEMENTS(incomplete); ++i)
        g_assert_cmpstr(luminux_title_layout(incomplete[i]), ==, "close,minimize,maximize:");
    const char *complete[] = {
        "close,minimize,maximize:", "menu:minimize,maximize,close", ":minimize,maximize,close",
        "close:spacer,minimize,maximize", "minimize,maximize:close"
    };
    for (unsigned i = 0; i < G_N_ELEMENTS(complete); ++i)
        g_assert_true(luminux_title_layout(complete[i]) == complete[i]);
    return 0;
}
