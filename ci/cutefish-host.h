// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
namespace cutefish::input { class InputManager; }
namespace luminux {
bool connectHost(cutefish::input::InputManager *input, int width, int height);
void pollHost();
bool needsFrame();
void present(int width, int height);
}
