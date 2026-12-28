// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
namespace cutefish::input { class InputManager; }
namespace luminux {
bool connectHost(cutefish::input::InputManager *input, int width, int height);
void pollHost();
bool needsFrame();
bool beginDraw(int rate);
bool checkRenderer();
void present(int width, int height, int x, int y, int w, int h, int rate);
}
