// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.net.LocalServerSocket
import android.net.LocalSocket
import android.os.ParcelFileDescriptor
import android.system.Os
import android.system.OsConstants.*
import android.system.StructPollfd
import java.io.Closeable
import java.io.File
import java.nio.file.Files
import java.nio.file.Path
import java.security.SecureRandom
import java.util.Base64
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

internal const val LIVE_UNAVAILABLE="Couldn’t mount Home. Reconnect the original drive, check root access and use a local writable drive with FUSE support. Luminux won’t open an empty Home."
internal const val LIVE_MOVE_ERROR="Couldn’t finish moving Home. Check root access, FUSE support and free space on the destination."
internal const val LIVE_REQUIRES_ROOT="This Home uses a private Linux mount. Start it in chroot, or move Home back to internal storage before using PRoot."

internal class LiveRef(val id:UUID=UUID.randomUUID(),
                       val key:ByteArray=ByteArray(32).also { SecureRandom().nextBytes(it) }) {
    init { require(key.size==32) }
    val name get()="home-$id.lxhdb"
    fun encode()=id.toString()+"|"+Base64.getEncoder().encodeToString(key)
    companion object {
        fun parse(value:String)=LiveRef(UUID.fromString(value.substringBefore('|')),
            Base64.getDecoder().decode(value.substringAfter('|')))
    }
}

// A single opened document is handed to a dropped-UID server. No root path
// is derived from a provider, and the only argument to su is a random ticket
// alongside the existing fixed launcher parameters. Keep the provider lease
// open until the last transfer, even for a provider with close notification.
private class LiveChannel(val volume:ParcelFileDescriptor,private val ref:LiveRef,
                          private val create:Boolean):Closeable {
    val ticket=UUID.randomUUID()
    private val listener=try { LocalServerSocket("luminux-home-$ticket") }
        catch(e:Exception) { volume.close(); throw e }
    @Volatile private var closed=false
    @Volatile var directory:ParcelFileDescriptor?=null
        private set

    fun connect(process:Process?=null):LocalSocket {
        val poll=StructPollfd().also {
            it.fd=listener.fileDescriptor
            it.events=POLLIN.toShort()
        }
        val deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(60)
        while(true) {
            check(!closed && System.nanoTime()<deadline && process?.isAlive!=false)
            if(Os.poll(arrayOf(poll),250)==0) continue
            val socket=listener.accept()
            try {
                if(socket.peerCredentials.uid!=0) {
                    socket.close()
                    continue
                }
                listener.close()
                socket.soTimeout=35000
                socket.setFileDescriptorsForSend(arrayOf(volume.fileDescriptor))
                socket.outputStream.write(byteArrayOf(if(create) 1 else 0)+ref.key)
                val status=socket.inputStream.read()
                val rights=socket.ancillaryFileDescriptors ?: error(LIVE_UNAVAILABLE)
                try {
                    check(status=='H'.code && rights.size==1 && S_ISDIR(Os.fstat(rights[0]).st_mode))
                    synchronized(this) {
                        check(!closed)
                        directory=ParcelFileDescriptor.dup(rights[0])
                    }
                } finally { rights.forEach { Os.close(it) } }
                return socket
            } catch(e:Exception) {
                socket.close()
                throw e
            }
        }
    }

    @Synchronized fun releaseDirectory() {
        directory?.close()
        directory=null
    }
    @Synchronized override fun close() {
        closed=true
        runCatching { listener.close() }
        runCatching { releaseDirectory() }
        volume.close()
    }
}

// Opening a mount for migration is distinct from a running guest. Only the
// returned directory FD can reach this mount. No mount in Android's namespace.
internal interface LiveVolumes {
    fun <T> mounted(token:String,ref:LiveRef,create:Boolean,block:(Path)->T):T
    fun discard(token:String,ref:LiveRef)
}

internal class AndroidVolumes(private val app:Context,private val item:Installed,
                              private val folder:File):LiveVolumes {
    override fun discard(token:String,ref:LiveRef)=ExternalBulk(app.contentResolver,token,item).discardLive(ref)

    override fun <T> mounted(token:String,ref:LiveRef,create:Boolean,block:(Path)->T):T {
        check(item.mode==Mode.CHROOT)
        val disk=ExternalBulk(app.contentResolver,token,item)
        LiveChannel(disk.openLive(ref,create),ref,create).use { channel ->
            val manager=GuestRuntime(File(app.applicationInfo.nativeLibraryDir),app.cacheDir)
            val args=manager.chroot(File(folder,"rootfs"),"home",home=channel.ticket)
            val process=ProcessBuilder(args).redirectErrorStream(true).start()
            process.outputStream.close()
            thread(name="Home mount output",isDaemon=true) {
                runCatching { process.inputStream.use { input ->
                    val buffer=ByteArray(1024)
                    while(input.read(buffer)>=0) Unit
                } }
            }
            try {
                channel.connect(process).use { socket ->
                    val path=File("/proc/self/fd/"+checkNotNull(channel.directory).fd+"/.").toPath()
                    val result=try { block(path) } finally { channel.releaseDirectory() }
                    socket.outputStream.write('Q'.code)
                    check(socket.inputStream.read()=='D'.code && process.waitFor(10,TimeUnit.SECONDS) &&
                        process.exitValue()==0) { LIVE_UNAVAILABLE }
                    return result
                }
            } finally {
                if(!process.waitFor(2,TimeUnit.SECONDS)) process.destroy()
            }
        }
    }
}

internal object MountedHomes {
    private val channels=ConcurrentHashMap<File,LiveChannel>()
    fun reserve(app:Context,item:Installed,task:Task,mode:Mode):UUID? {
        if(task!=Task.DESKTOP && task!=Task.SHELL) return null
        val choice=homeSelection(app,item)
        if(!choice.live) return null
        check(mode==Mode.CHROOT && item.mode==Mode.CHROOT) { LIVE_REQUIRES_ROOT }
        try {
            val ref=checkNotNull(storagePreferences(app,item).liveRef())
            val source=ExternalBulk(app.contentResolver,choice.token,item)
            val channel=LiveChannel(source.openLive(ref,false),ref,false)
            if(channels.putIfAbsent(item.folder,channel)!=null) {
                channel.close()
                error(LIVE_UNAVAILABLE)
            }
            thread(name="Home mount handshake",isDaemon=true) {
                try { channel.connect().close() }
                catch(_:Exception) {
                    if(channels[item.folder]===channel)
                        android.os.Handler(app.mainLooper).post { Sessions.failure=LIVE_UNAVAILABLE }
                }
            }
            return channel.ticket
        } catch(_:Exception) { error(LIVE_UNAVAILABLE) }
    }
    fun failed(item:Installed)=channels[item.folder]?.let { it.directory==null }==true
    fun root(item:Installed):File? {
        val channel=channels[item.folder] ?: return null
        val descriptor=channel.directory ?: throw TransferError(LIVE_UNAVAILABLE)
        return File("/proc/self/fd/"+descriptor.fd+"/.")
    }
    fun close(item:Installed) { channels.remove(item.folder)?.close() }
}
