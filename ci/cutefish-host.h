// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
namespace cutefish::input { class InputManager; }
namespace cutefish::wayland { class InputMethodManager; }
namespace luminux {
bool connectHost(cutefish::input::InputManager *input, int width, int height);
void pollHost(cutefish::wayland::InputMethodManager *ime);
void serviceReadback(int rate);
void releaseReadback();
bool needsFrame();
void beginDraw();
bool checkRenderer();
void present(int width, int height, int x, int y, int w, int h, int rate);
}
