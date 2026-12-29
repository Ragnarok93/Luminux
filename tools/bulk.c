// SPDX-License-Identifier: GPL-3.0-or-later
// Android filesystems may reject hard links. Plain rename(2) can replace
// newly created guest files, so fail closed if NOREPLACE isn't supported.
#include <errno.h>
#include <fcntl.h>
#include <jni.h>
#include <limits.h>
#include <sys/syscall.h>
#include <unistd.h>

#ifndef RENAME_NOREPLACE
#define RENAME_NOREPLACE 1
#endif

// Use standard UTF-8, including four-byte characters, not JNI modified UTF-8.
static int path(JNIEnv *env, jbyteArray bytes, char *out) {
    jsize n = (*env)->GetArrayLength(env, bytes);
    if (n <= 0 || n >= PATH_MAX) return ENAMETOOLONG;
    (*env)->GetByteArrayRegion(env, bytes, 0, n, (jbyte *)out);
    if ((*env)->ExceptionCheck(env)) return EINVAL;
    out[n] = 0;
    return 0;
}

JNIEXPORT jint JNICALL
Java_app_luminux_android_BulkPublish_move(JNIEnv *env, jobject self,
                                          jbyteArray stage, jbyteArray target) {
    (void)self;
    char from[PATH_MAX], to[PATH_MAX];
    int err = path(env, stage, from);
    if (!err) err = path(env, target, to);
    if (err) return err;
    return syscall(__NR_renameat2, AT_FDCWD, from, AT_FDCWD, to, RENAME_NOREPLACE) == 0
        ? 0 : errno;
}
