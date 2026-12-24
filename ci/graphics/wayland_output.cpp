// SPDX-License-Identifier: GPL-3.0-or-later
#include <android/hardware_buffer_jni.h>
#include "wayland_pixels.h"

// No guest file descriptor or Android graphics handle crosses this boundary.
// The Java caller holds both objects until unlock completes.
extern "C" JNIEXPORT jboolean JNICALL
Java_app_luminux_android_HardwareFrames_write(JNIEnv* env, jobject, jobject target,
        jobject source, jint width, jint height, jint tag) {
    auto* buffer = AHardwareBuffer_fromHardwareBuffer(env, target);
    auto* pixels = static_cast<const uint8_t*>(env->GetDirectBufferAddress(source));
    const auto bytes = env->GetDirectBufferCapacity(source);
    if (!buffer || !pixels || bytes < 0) return JNI_FALSE;
    AHardwareBuffer_Desc desc{};
    AHardwareBuffer_describe(buffer, &desc);
    if (desc.format != AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM || desc.layers != 1 ||
        desc.width != uint32_t(width) || desc.height != uint32_t(height)) return JNI_FALSE;
    void* address = nullptr;
    if (AHardwareBuffer_lock(buffer, AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN,
                             -1, nullptr, &address)) return JNI_FALSE;
    const bool ok = writeWaylandPixels(static_cast<uint8_t*>(address), desc.stride, pixels,
                                       size_t(bytes), width, height, tag);
    // A null fence pointer makes unlock synchronous on this worker thread.
    return AHardwareBuffer_unlock(buffer, nullptr) == 0 && ok;
}
