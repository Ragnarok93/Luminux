# SPDX-License-Identifier: MIT
"""Build-time changes for the private Mesa 25.0.7 GLVND vendor only."""
from pathlib import Path


def change(name, old, new):
    path = Path(name)
    text = path.read_text()
    if text.count(old) != 1:
        raise SystemExit(f"Unexpected Mesa source in {name}")
    path.write_text(text.replace(old, new))


# Only an explicitly selected Zink screen on a display with SHM but no
# render-node protocol qualifies. Keep Kopper, its native window and its
# Vulkan swapchain. Do not fall into drisw with a Zink GL context.
platform = "src/egl/drivers/dri2/platform_wayland.c"
change(platform, """   if (disp->Options.Zink) {
      if (!dri2_initialize_wayland_drm_extensions(dri2_dpy) && !disp->Options.ForceSoftware)""",
       """   const bool shm_kopper = disp->Options.Zink && !disp->Options.FallbackZink &&
                           dri2_dpy->wl_shm && !dri2_dpy->wl_dmabuf &&
                           !dri2_dpy->wl_drm_name;
   if (disp->Options.Zink && !shm_kopper) {
      if (!dri2_initialize_wayland_drm_extensions(dri2_dpy) && !disp->Options.ForceSoftware)""")
# EGLDevice has no display FD. This flag selects the fd-less EGLDevice
# metadata only, after dri2_create_screen already selected Vulkan via Kopper.
change(platform, "if (!dri2_setup_device(disp, disp->Options.ForceSoftware)) {",
       "if (!dri2_setup_device(disp, shm_kopper || disp->Options.ForceSoftware)) {")
# A failed explicit Zink initialization must not retry with drisw and
# a Zink GL context that cannot deliver frames to the native window.
change("src/egl/main/eglapi.c",
       """      if (!_eglDriver.Initialize(disp)) {
         if (disp->Options.ForceSoftware)""",
       """      if (!_eglDriver.Initialize(disp)) {
         if (disp->Options.ForceSoftware ||
             (disp->Options.Zink && disp->Platform == _EGL_PLATFORM_WAYLAND))""")
# Private SONAME and relative lookup avoid any LD_LIBRARY_PATH changes.
change("src/gallium/targets/dri/meson.build",
       "libgallium_name = 'gallium-@0@'.format(meson.project_version())",
       "libgallium_name = 'gallium-luminux'")
change("src/egl/meson.build", "  version : egl_lib_version,",
       "  build_rpath : '$ORIGIN',\n  version : egl_lib_version,")
