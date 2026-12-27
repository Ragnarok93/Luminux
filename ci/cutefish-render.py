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


before(
    "src/render/egl_renderer.h",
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
        m_luminuxTarget = std::move(next);
        m_luminuxDirty = true;
    }

    // Tick animations even when idle. Retry a full host queue on the next
    // tick, and refresh a newly attached viewer within one second.
    if (!m_luminuxDirty && now - m_luminuxLast < 1000.0 && !luminux::needsFrame()
        && !m_scene.hasDamage(output) && !m_compositor.awaitsFrame(viewport))
        return true;
    m_luminuxDirty = false;
    ++m_luminuxFrame;
    renderer.setOutputContext(output);
    if (!renderer.beginFrame(m_luminuxTarget.get()))
        return false;
    renderer.frameTime = now;
    m_compositor.updateTextures(renderer);
    // The scene includes the software cursor when there is no DRM plane.
    m_scene.render(renderer);
    luminux::present(m_outputModel.pixelSize.width(), m_outputModel.pixelSize.height());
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
    CF_INFO(cfWayland) << "Luminux headless GLES" << m_luminuxRenderer->glesRenderer();
    m_backendSubscriptions.push_back(m_compositor.repaintNeeded.connect([this](bool) {
        m_luminuxDirty = true;
    }));
"""),
    ("        m_sessionController.notifyFramePresented();", """        luminux::pollHost();
        if (!drawHeadless()) {
            CF_CRITICAL(cfWayland) << "Luminux failed to render the headless output";
            stop();
            mainLoop()->quit();
            return;
        }
"""),
    ("    m_backend.reset();", """    if (m_luminuxTarget) {
        m_luminuxRenderer->releaseTarget(m_luminuxTarget.get());
        m_luminuxTarget.reset();
    }
    m_luminuxRenderer.reset();
"""),
)
