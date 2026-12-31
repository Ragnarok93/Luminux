// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption.*
import java.nio.file.StandardOpenOption.*
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.*

// Android controls the helper arguments for a pre-authorized desktop.
// No guest addresses, command lines, stdout or stderr travel through Android.
internal class KvmWorker(private val app:Context,private val item:Installed,
                         private val dir:File,private val lease:FileOutputStream,
                         private val allowGpu:Boolean) {
    companion object {
        // A second installation must not reserve another guest.
        private val reserved=AtomicBoolean(false)
    }
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.IO)
    private var worker:Job?=null
    val busy get()=reserved.get()
    val running get()=worker?.isActive==true

    // Admission and teardown are serialized on Android's main thread.
    fun decline(busy:Boolean=false) {
        scope.launch {
            if(lease.channel.isOpen) runCatching { publishKvmState(dir,if(busy) "busy" else "cancelled") }
        }
    }

    fun start(request:CutefishRequest.Kvm):Boolean {
        if(!reserved.compareAndSet(false,true)) {
            decline(busy=true)
            return false
        }
        worker=scope.launch {
            try {
                val state=runCatching { launchHelper(request) }.getOrDefault("failed")
                if(lease.channel.isOpen) runCatching { publishKvmState(dir,state) }
            } finally {
                reserved.set(false)
            }
        }
        return true
    }

    private fun launchHelper(request:CutefishRequest.Kvm):String {
        val display=UUID.fromString(dir.name.removePrefix("display-"))
        check(dir.name=="display-$display" && dir.parentFile==app.filesDir)
        val runtime=GuestRuntime(File(app.applicationInfo.nativeLibraryDir),app.cacheDir)
        val action=if(request.system) "kvm-system" else "kvm"
        val node=chooseNode(allowGpu && request.render,::openable)
        val builder=ProcessBuilder(runtime.chroot(File(item.folder,"rootfs"),action,display,node))
            .directory(app.filesDir).redirectErrorStream(true).redirectOutput(File("/dev/null"))
        builder.environment().apply {
            clear()
            put("PATH",System.getenv("PATH") ?: "/system/bin:/system/xbin")
        }
        if(!lease.channel.isOpen) return "cancelled"
        val child=builder.start()
        try {
            child.outputStream.close()
            // Session loss releases the lock monitored by the native subreaper.
            // A root manager can also remain waiting for approval before exec.
            while(lease.channel.isOpen && !child.waitFor(500,TimeUnit.MILLISECONDS)) Unit
            if(!child.waitFor(9,TimeUnit.SECONDS)) return "failed"
            return when(child.exitValue()) {
                0 -> "stopped"
                124 -> "unavailable"
                else -> "failed"
            }
        } finally {
            if(child.isAlive) child.destroyForcibly()
        }
    }

    suspend fun stopBeforeDesktop() {
        val active=worker ?: return
        drainKvm(dir,active)
    }

    suspend fun finish() {
        worker?.join()
        scope.cancel()
    }
}

// Ask this display's controller to flush and unmount Home. Do not close
// the shared lease until QEMU has exited or the shutdown deadline expires.
internal suspend fun drainKvm(dir:File,worker:Job,timeoutMs:Long=20_000L) {
    if(!worker.isActive) return
    withContext(Dispatchers.IO) {
        runCatching { Files.createFile(dir.toPath().resolve("luminux-kvm.stop")) }
    }
    withTimeoutOrNull(timeoutMs) { worker.join() }
}

// Replace the entry instead of following a guest-created status symlink.
internal fun publishKvmState(dir:File,state:String) {
    val tmp=dir.toPath().resolve(".kvm-"+UUID.randomUUID())
    val out=Files.newOutputStream(tmp,CREATE_NEW,WRITE)
    try {
        out.use { it.write(state.toByteArray()) }
        Files.move(tmp,dir.toPath().resolve("luminux-kvm.status"),ATOMIC_MOVE,REPLACE_EXISTING)
    } finally { Files.deleteIfExists(tmp) }
}
