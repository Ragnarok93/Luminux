#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add Luminux's private parent Wayland surface to the no-DRM backend."""
from pathlib import Path

def change(path, old, new):
    target = Path(path)
    text = target.read_text()
    if text.count(old) != 1:
        raise ValueError(f"Unexpected Cutefish source in {path}")
    target.write_text(text.replace(old, new))

shell = "src/core/compositor_shell.cpp"
change(shell, '#include "backend/headless/headless_backend.h"',
       '#include "backend/headless/headless_backend.h"\n#include "core/luminux_host.h"')
change(shell, '    m_headless =\n', '''    const auto size = backend::HeadlessBackend::outputSize();
    if (!luminux::connectHost(&m_inputManager, size.width(), size.height())) {
        CF_CRITICAL(cfWayland) << "Could not attach to the outer Wayland output";
        return false;
    }
    m_headless =
''')
# Keep the source size stable during parent output changes. The viewporter
# scales the parent surface and the input adapter reverses that transform.
backend = "src/backend/headless/headless_backend"
change(backend + ".h", "static base::Size outputSize() { return base::Size(1920, 1080); }",
       "static base::Size outputSize();")
change(backend + ".cpp", "namespace cutefish::backend {", '''#include <cstdlib>
#include <string_view>
namespace cutefish::backend {

base::Size HeadlessBackend::outputSize()
{
    const char *value = std::getenv("LUMINUX_GEOMETRY");
    const std::string_view geometry = value ? value : "";
    if (geometry == "1920x1080") return base::Size(1920, 1080);
    if (geometry == "1600x900") return base::Size(1600, 900);
    return base::Size(1280, 720);
}
''')
change(backend + ".cpp", "std::chrono::milliseconds(16)", "std::chrono::milliseconds(17)")
with Path("CMakeLists.txt").open("a") as cmake:
    cmake.write("""
target_sources(cutefish-compositor PRIVATE src/core/luminux_host.cpp)
target_link_libraries(cutefish-compositor PRIVATE PkgConfig::WaylandCaptureClient PkgConfig::GlesV2)
set_source_files_properties(src/core/luminux_host.cpp PROPERTIES COMPILE_OPTIONS "-O3")
""")
