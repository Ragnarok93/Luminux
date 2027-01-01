// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <glib.h>
#include <string.h>

// Firefox and Chromium parse exact, comma-separated GTK decoration tokens.
// In particular, a quote around an INI value can hide a single button.
// Never rearrange a complete layout, including split groups and spacers.
static const char *luminux_title_layout(const char *layout)
{
    const char *separator = layout ? strchr(layout, ':') : NULL;
    if (separator && !strchr(separator + 1, ':')) {
        g_auto(GStrv) items = g_strsplit_set(layout, ",:", -1);
        unsigned close = 0, minimize = 0, maximize = 0;
        for (char **button = items; *button; ++button) {
            if (!strcmp(*button, "close")) ++close;
            else if (!strcmp(*button, "minimize")) ++minimize;
            else if (!strcmp(*button, "maximize")) ++maximize;
        }
        if (close == 1 && minimize == 1 && maximize == 1)
            return layout;
    }
    return "close,minimize,maximize:";
}
