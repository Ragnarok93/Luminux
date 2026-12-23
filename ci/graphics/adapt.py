"""DroidDeck loader adaptations for Luminux. Fail if source context changes."""
from pathlib import Path

def replace(path, before, after):
    source = Path(path).read_text()
    assert source.count(before) == 1, before
    Path(path).write_text(source.replace(before, after))

loader = 'waylandcomp/src/vk_loader.c'
# No priority overrides. Use an in-memory scratch file on API 29+.
replace(loader, ' | ADRENOTOOLS_DRIVER_CONTEXT_PRIORITY', '')
replace(loader, '#include "vk_loader.h"', '#include "vk_loader.h"\n#include <android/api-level.h>')
replace(loader, 'if (asprintf(', 'if (android_get_device_api_level() < 29 && asprintf(')
replace(loader, '"%stemp", driver_path', '"%s/../.scratch", driver_path')
replace(loader, '"DroidDeckWayland"', '"LuminuxDisplay"')
# A successful Vulkan loader handle alone does not confirm that a custom HAL loaded.
# The renderer service serializes opens and checks this marker after instance creation.
replace(loader, 'if (!g_handle) {', 'if (!g_handle && !driver_path) {')
hook = 'adrenotools/src/hook/hook_impl.cpp'
replace(hook, '        return handle;\n    } else {',
        '        setenv("LUMINUX_LOADED_HAL", hook_params->customDriverDir.c_str(), 1);\n'
        '        return handle;\n    } else {')
replace(hook, '#include <cstdio>', '#include <cstdio>\n#include <cstdlib>')
replace('adrenotools/CMakeLists.txt', 'src/bcenabler.cpp', '')
