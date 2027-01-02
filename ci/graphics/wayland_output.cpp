// SPDX-License-Identifier: GPL-3.0-or-later
#include <android/hardware_buffer_jni.h>
#include <cstring>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#include "wayland_pixels.h"

// Stable DRM_IOCTL_VERSION UAPI layout. The Android NDK has no libdrm
// dependency. Query only the two render minors the session can bind.
extern "C" JNIEXPORT jint JNICALL
Java_app_luminux_android_RenderProbe_amd(JNIEnv*, jobject, jint minorNumber) {
    const char* path=minorNumber==128 ? "/dev/dri/renderD128" :
                     minorNumber==129 ? "/dev/dri/renderD129" : nullptr;
    if(!path) return -1;
    int fd=open(path,O_RDWR|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
    if(fd<0) return -1;
    struct Version {
        int majorVersion,minorVersion,patch;
        size_t nameLen;
        char* name;
        size_t dateLen;
        char* date;
        size_t descriptionLen;
        char* description;
    } version{};
    char name[32]{};
    version.nameLen=sizeof(name);
    version.name=name;
    struct stat st{};
    int result=-1;
    if(fstat(fd,&st)==0 && S_ISCHR(st.st_mode) &&
       ioctl(fd,_IOWR('d',0,Version),&version)==0 && version.nameLen>0)
        result=version.nameLen==6 && memcmp(name,"amdgpu",6)==0;
    close(fd);
    return result;
}

// No guest file descriptor or Android graphics handle crosses this boundary.
// The Java caller holds both objects until unlock completes.
extern "C" JNIEXPORT jboolean JNICALL
Java_app_luminux_android_HardwareFrames_write(JNIEnv* env, jobject, jobject target,
        jobject source, jint width, jint height, jint tag, jlongArray dirty) {
    if (height <= 0 || height > 1080 || width <= 0 || width > 1920) return JNI_FALSE;
    uint64_t tiles[34];
    uint64_t usage = AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN;
    if (dirty) {
        const int rows = (height+31)/32;
        if (env->GetArrayLength(dirty) != rows) return JNI_FALSE;
        jlong masks[34];
        env->GetLongArrayRegion(dirty, 0, rows, masks);
        if (env->ExceptionCheck()) return JNI_FALSE;
        for (int i = 0; i < rows; ++i) tiles[i] = uint64_t(masks[i]);
        usage |= AHARDWAREBUFFER_USAGE_CPU_READ_RARELY;
    }
    auto* buffer = AHardwareBuffer_fromHardwareBuffer(env, target);
    auto* pixels = static_cast<const uint8_t*>(env->GetDirectBufferAddress(source));
    const auto bytes = env->GetDirectBufferCapacity(source);
    if (!buffer || !pixels || bytes < 0) return JNI_FALSE;
    AHardwareBuffer_Desc desc{};
    AHardwareBuffer_describe(buffer, &desc);
    if (desc.format != AHARDWAREBUFFER_FORMAT_R8G8B8A8_UNORM || desc.layers != 1 ||
        desc.width != uint32_t(width) || desc.height != uint32_t(height)) return JNI_FALSE;
    void* address = nullptr;
    if (AHardwareBuffer_lock(buffer, usage,
                             -1, nullptr, &address)) return JNI_FALSE;
    const bool ok = writeWaylandPixels(static_cast<uint8_t*>(address), desc.stride, pixels,
                                       size_t(bytes), width, height, tag, dirty ? tiles : nullptr);
    // A null fence pointer makes unlock synchronous on this worker thread.
    return AHardwareBuffer_unlock(buffer, nullptr) == 0 && ok;
}
