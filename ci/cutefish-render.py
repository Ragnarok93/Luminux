#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add an EGL output to the pinned Cutefish 1140e120 headless clock.

Run after the Luminux host adapter in the compositor source tree. The render
sequence follows Cutefish's display_runtime.cpp and the context setup follows
tests/egl_test_util.h (Copyright 2026 Reion Wong, BSD-3-Clause).
"""

from pathlib import Path


def before(file, *insertions):
    path = Path(file)
    source = path.read_text()
    for anchor, code in insertions:
        if source.count(anchor) != 1:
            raise SystemExit(f"Unexpected Cutefish source in {path} at {anchor!r}")
        source = source.replace(anchor, code + anchor)
    path.write_text(source)


# Like the menubar's BarLabel, this placeholder is painted into a faded
# layer. LCD channel masks baked into that texture no longer match physical
# subpixels after the Android viewer scales it. Keep greyscale AA local to
# the placeholder, leaving the real text field and font settings alone.
before(
    "src/shell/launchpad/launchpad_search_field.cpp",
    ("    m_label->setColor(kWhite);", "    m_label->setSubpixelAntialiasing(false);\n"),
)

before(
    "src/render/egl_renderer.h",
    ("    void releaseTarget(EglRenderTarget *target);",
     "    bool bindForReadback() { return m_context->isCurrent() || makeContextCurrent(); }\n"),
    ("    static std::unique_ptr<EglRenderer> create(gbm_device *device, uint32_t format);",
     "    static std::unique_ptr<EglRenderer> createSurfaceless();\n"),
)

before(
    "src/render/egl_renderer.cpp",
    ("std::unique_ptr<EglRenderer> EglRenderer::create(gbm_device *device, uint32_t format)",
     """std::unique_ptr<EglRenderer> EglRenderer::createSurfaceless()
{
    auto context = EglContext::createSurfaceless();
    if (!context)
        return nullptr;
    auto renderer = std::unique_ptr<EglRenderer>(new EglRenderer(std::move(context)));
    if (!renderer->initPrograms())
        return nullptr;
    return renderer;
}

"""),
)

# This one pbuffer stays bound to the same retained color storage. There
# is no window swapchain to rotate. Keep Cutefish's scene damage and its
# backdrop dependency expansion, including full redraw on invalidation.
before(
    "src/render/egl_render_target.h",
    ("    bool damagePrepared() const", """    void retainForReadback() { m_luminuxRetained = true; }
    base::Rect readbackDamage() const {
        return m_damagePrepared ? m_frameDamage : base::Rect(base::Point(), size());
    }

"""),
    ("    bool m_damageValid = false;", "    bool m_luminuxRetained = false;\n"),
)
before(
    "src/render/egl_render_target.cpp",
    ("    m_frameDamage = physicalDamage(damage, context, size());", """    if (m_luminuxRetained) {
        m_frameDamage = m_damageValid ? physicalDamage(damage, context, size()) : full;
        return coverSamples(m_frameDamage, samples, context, size());
    }
"""),
    ("    bool ok = false;", """    if (m_luminuxRetained) {
        m_damageValid = m_damagePrepared;
        return true;
    }
"""),
)

before(
    "src/core/compositor_shell.h",
    ("namespace backend {", """namespace render {
class EglRenderer;
class EglRenderTarget;
}

"""),
    ("    bool initHeadless();", "    bool drawHeadless();\n"),
    ("    std::unique_ptr<backend::HeadlessBackend> m_headless;",
     """    std::unique_ptr<render::EglRenderer> m_luminuxRenderer;
    std::unique_ptr<render::EglRenderTarget> m_luminuxTarget;
    uint64_t m_luminuxFrame = 0;
    double m_luminuxLast = -1000;
    bool m_luminuxDirty = true;
"""),
)

before(
    "src/core/compositor_shell.cpp",
    ("            m_backend->expectAnimation();", """            if (!m_backend)
                return;
"""),
    ("bool CompositorShell::initHeadless()", """bool CompositorShell::drawHeadless()
{
    auto &renderer = *m_luminuxRenderer;
    // Service the last frame even if the scene is now completely idle.
    if (!renderer.bindForReadback())
        return false;
    luminux::serviceReadback(m_headless->refreshRate());
    const auto &model = m_outputModel;
    const double now = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    m_compositor.frameStarted(now);
    const base::Rect viewport(model.position, model.logicalSize());
    const render::OutputRenderContext output{
            model.name, viewport, model.pixelSize, model.renderScale,
            static_cast<uint32_t>(model.transform), m_luminuxFrame + 1, model.nativeContentRect};
    if (!m_luminuxTarget || m_luminuxTarget->size() != model.pixelSize) {
        auto next = render::EglRenderTarget::createPbuffer(
                renderer.eglDisplay(), renderer.eglConfig(), model.pixelSize);
        if (!next)
            return false;
        if (m_luminuxTarget)
            renderer.releaseTarget(m_luminuxTarget.get());
        next->retainForReadback();
        m_luminuxTarget = std::move(next);
        m_luminuxDirty = true;
    }

    // Tick animations even when idle. Retry a full host queue on the next
    // tick, and refresh a newly attached viewer within one second.
    if (!m_luminuxDirty && now - m_luminuxLast < 1000.0 && !luminux::needsFrame()
        && !m_scene.hasDamage(output) && !m_compositor.awaitsFrame(viewport))
        return true;
    luminux::beginDraw();
    m_luminuxDirty = false;
    ++m_luminuxFrame;
    renderer.setOutputContext(output);
    if (!renderer.beginFrame(m_luminuxTarget.get()))
        return false;
    renderer.frameTime = now;
    m_compositor.updateTextures(renderer);
    // The scene includes the software cursor when there is no DRM plane.
    m_scene.render(renderer);
    const auto damage = m_luminuxTarget->readbackDamage();
    luminux::present(model.pixelSize.width(), model.pixelSize.height(), damage.x(), damage.y(),
                     damage.width(), damage.height(), m_headless->refreshRate());
    renderer.frameTime = -1;
    m_luminuxLast = now;
    return renderer.endFrame();
}

"""),
    ("    m_backendSubscriptions.push_back(m_headless->aboutToPresent.connect([this] {",
     """    m_luminuxRenderer = render::EglRenderer::createSurfaceless();
    if (!m_luminuxRenderer) {
        CF_CRITICAL(cfWayland) << "Luminux could not initialize surfaceless EGL";
        return false;
    }
    if (!luminux::checkRenderer())
        return false;
    CF_INFO(cfWayland) << "Luminux headless GLES" << m_luminuxRenderer->glesRenderer();
    m_backendSubscriptions.push_back(m_compositor.repaintNeeded.connect([this](bool) {
        m_luminuxDirty = true;
    }));
"""),
    ("        m_sessionController.notifyFramePresented();", """        luminux::pollHost(m_globals ? m_globals->inputMethod() : nullptr);
        if (!drawHeadless()) {
            CF_CRITICAL(cfWayland) << "Luminux failed to render the headless output";
            stop();
            mainLoop()->quit();
            return;
        }
"""),
    ("    m_backend.reset();", """    if (m_luminuxRenderer && m_luminuxRenderer->bindForReadback())
        luminux::releaseReadback();
    if (m_luminuxTarget) {
        m_luminuxRenderer->releaseTarget(m_luminuxTarget.get());
        m_luminuxTarget.reset();
    }
    m_luminuxRenderer.reset();
"""),
)
