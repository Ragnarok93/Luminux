// SPDX-License-Identifier: GPL-3.0-or-later
#include "render/gl_texture.h"
#include <GLES3/gl3.h>
#include <array>
#include <cassert>
#include <cstdio>
#include <vector>

// A real device reset is unsuitable for a shared builder. Only this binary
// wraps the GL query and only its second invocation injects one lost context.
static bool lost;
extern "C" GLenum __real_glGetError();
extern "C" GLenum __wrap_glGetError()
{
    if (lost) {
        lost = false;
        return 0x0507; // GL_CONTEXT_LOST
    }
    return __real_glGetError();
}

int main(int argc, char **)
{
    using namespace cutefish::render;
    auto context = EglContext::createSurfaceless();
    assert(context);
    std::printf("Cutefish upload test renderer: %s\n", context->renderer().c_str());
    GlTextureUploader uploader(context);
    constexpr auto format = PixelFormat::Rgba8888;
    std::array<uint8_t, 16> pixels{};
    if (argc == 2) {
        lost = true;
        uploader.create({2, 2}, pixels.data(), 8, format);
        return 1; // The renderer must exit with 92 before returning.
    }

    GLint limit = 0;
    glGetIntegerv(GL_MAX_TEXTURE_SIZE, &limit);
    assert(limit > 0 && limit <= 1048576);
    std::vector<uint8_t> row((limit + 1) * 4);
    assert(!uploader.create({limit + 1, 1}, row.data(), (limit + 1) * 4, format));
    assert(glGetError() == GL_NO_ERROR);

    // Keep the logical texture at 2x2 but shrink its storage. A normal
    // update now generates a real out-of-bounds GLES subimage error.
    auto texture = uploader.create({2, 2}, pixels.data(), 8, format);
    assert(texture);
    glBindTexture(GL_TEXTURE_2D, static_cast<GlTexture *>(texture.get())->name());
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 1, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, pixels.data());
    glBindTexture(GL_TEXTURE_2D, 0);
    assert(glGetError() == GL_NO_ERROR);
    assert(!uploader.update(texture.get(), pixels.data(), 8, format));
    assert(glGetError() == GL_NO_ERROR);

    texture = uploader.create({2, 2}, pixels.data(), 8, format);
    assert(texture);
    pixels[0] = pixels[7] = pixels[10] = pixels[13] = 255;
    assert(uploader.update(texture.get(), pixels.data(), 8, format));
    GLuint fbo = 0;
    glGenFramebuffers(1, &fbo);
    glBindFramebuffer(GL_FRAMEBUFFER, fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D,
                           static_cast<GlTexture *>(texture.get())->name(), 0);
    assert(glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE);
    std::array<uint8_t, 16> actual{};
    glReadPixels(0, 0, 2, 2, GL_RGBA, GL_UNSIGNED_BYTE, actual.data());
    glDeleteFramebuffers(1, &fbo);
    assert(glGetError() == GL_NO_ERROR && actual == pixels);
}
