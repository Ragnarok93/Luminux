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
import java.util.concurrent.CountDownLatch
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
private class LiveChannel(@Volatile private var volume:ParcelFileDescriptor,private val ref:LiveRef,
                          private val create:Boolean,private val reopen:(()->ParcelFileDescriptor)?=null):Closeable {
    val ticket=UUID.randomUUID()
    private val listener=try { LocalServerSocket("luminux-home-$ticket") }
        catch(e:Exception) { volume.close(); throw e }
    @Volatile private var closed=false
    @Volatile private var aborted=false
    @Volatile private var control:LocalSocket?=null
    @Volatile private var result=HomeRelease.UNAVAILABLE
    private val connected=CountDownLatch(1)
    private val finished=CountDownLatch(1)
    @Volatile var directory:ParcelFileDescriptor?=null
        private set

    fun connect(process:Process?=null,move:HomeMoveControl?=null):LocalSocket {
        val poll=StructPollfd().also {
            it.fd=listener.fileDescriptor
            it.events=POLLIN.toShort()
        }
        val deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(60)
        while(true) {
            check(!closed && !aborted && System.nanoTime()<deadline && process?.isAlive!=false)
            if(Os.poll(arrayOf(poll),250)==0) continue
            val socket=listener.accept()
            try {
                if(socket.peerCredentials.uid!=0) {
                    socket.close()
                    continue
                }
                listener.close()
                synchronized(this) {
                    check(!closed && !aborted)
                    control=socket
                }
                // Authentication completes the root wait. The independent
                // mount handshake starts here, never on listener polling.
                move?.step(MoveStep.MOUNT)
                socket.soTimeout=55000
                fun offer():Int {
                    socket.setFileDescriptorsForSend(arrayOf(volume.fileDescriptor))
                    socket.outputStream.write(byteArrayOf(if(create) 1 else 0)+ref.key)
                    return socket.inputStream.read()
                }
                var status=offer()
                // The same authenticated helper asks for a fresh document only
                // before serving any files. Never remap a running filesystem.
                if(reopen!=null && retryLiveOpen(status,create)) {
                    result=homeOpenFailure(status)
                    volume.close()
                    val fresh=reopen.invoke()
                    synchronized(this) {
                        if(closed) {
                            fresh.close()
                            error(LIVE_UNAVAILABLE)
                        }
                        volume=fresh
                    }
                    status=offer()
                }
                result=homeOpenFailure(status)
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

    // The last reference held by Android pins the private FUSE mount. Drop
    // it before waiting for the server to fsync, unlock and close the file.
    fun serveSession() {
        try {
            connect().use { socket ->
                result=HomeRelease.UNCONFIRMED
                val poll=StructPollfd().also {
                    it.fd=socket.fileDescriptor
                    it.events=POLLIN.toShort()
                }
                connected.countDown()
                while(!closed && Os.poll(arrayOf(poll),500)==0) Unit
                if(!closed && socket.inputStream.read()=='D'.code) {
                    checkProvider()
                    result=HomeRelease.RELEASED
                }
            }
        } catch(_:Exception) {
            // Only the bounded status is exposed outside this channel.
        } finally {
            connected.countDown()
            finished.countDown()
        }
    }

    // The Android provider can report a late write failure independently
    // of the FUSE daemon, including on a new installation's offline mount.
    fun checkProvider() = volume.checkError()

    // If an operation cannot reach its next copy checkpoint, let the
    // private broker unwind the mount. Never close the borrowed directory
    // here: the copy thread may still be resolving /proc/self/fd/<number>.
    @Synchronized fun abortMigration() {
        aborted=true
        runCatching { control?.shutdownOutput() }
        runCatching { control?.shutdownInput() }
    }

    fun drainMigration(socket:LocalSocket,process:Process) {
        releaseDirectory()
        socket.outputStream.write('Q'.code)
        check(socket.inputStream.read()=='D'.code && process.waitFor(10,TimeUnit.SECONDS) &&
            process.exitValue()==0) { LIVE_UNAVAILABLE }
        checkProvider()
    }

    fun finish():HomeRelease {
        if(!connected.await(2,TimeUnit.SECONDS)) return HomeRelease.UNAVAILABLE
        releaseDirectory()
        if(!finished.await(25,TimeUnit.SECONDS)) return HomeRelease.UNCONFIRMED
        return result
    }

    fun online():Boolean {
        if(directory==null) return true
        return finished.count!=0L && Os.pread(volume.fileDescriptor,ByteArray(1),0,1,0L)==1
    }

    @Synchronized fun releaseDirectory() {
        directory?.close()
        directory=null
    }
    @Synchronized override fun close() {
        closed=true
        runCatching { listener.close() }
        runCatching { control?.close() }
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
                              private val folder:File,private val control:HomeMoveControl?=null):LiveVolumes {
    override fun discard(token:String,ref:LiveRef)=ExternalBulk(app.contentResolver,token,item).discardLive(ref)

    override fun <T> mounted(token:String,ref:LiveRef,create:Boolean,block:(Path)->T):T {
        check(item.mode==Mode.CHROOT)
        control?.checkpoint()
        val disk=ExternalBulk(app.contentResolver,token,item,control)
        val move=control
        if(create && move!=null && canStageHome(move.snapshot(),app.cacheDir.usableSpace)) {
            // Keep random database growth and syncs off removable media.
            // Only the final sequential write touches the new document.
            disk.checkLiveFolder()
            move.stageLocally()
            return withHomeScratch(app.cacheDir) { scratch ->
                val result=mount(ParcelFileDescriptor.dup(scratch.fd),ref,true,block)
                move.checkpoint()
                disk.openLive(ref,true).use { target ->
                    move.step(MoveStep.SPACE)
                    val space=Os.fstatvfs(target.fileDescriptor)
                    if(space.f_frsize>0) check(space.f_bavail>=
                        1+(scratch.length()-1)/space.f_frsize) { HOME_NO_SPACE }
                    ParcelFileDescriptor.AutoCloseOutputStream(target).use { output ->
                        writeHomeVolume(scratch.channel,output.channel,move)
                        target.checkError()
                    }
                }
                move.checkpoint()
                result
            }
        }
        return mount(disk.openLive(ref,create),ref,create,block)
    }

    private fun <T> mount(file:ParcelFileDescriptor,ref:LiveRef,create:Boolean,block:(Path)->T):T {
        LiveChannel(file,ref,create).use { channel ->
            control?.step(MoveStep.ROOT)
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
            val draining=CountDownLatch(1)
            val move=control
            if(move!=null) thread(name="Home move monitor",isDaemon=true) {
                while(!draining.await(250,TimeUnit.MILLISECONDS)) {
                    move.timeoutIfStalled()
                    if(move.cancelRequested) {
                        // Usually the copy stops at its next chunk and drains
                        // normally. Interrupt only a blocked channel, never a
                        // successful mount's final sync and release handshake.
                        if(!draining.await(2,TimeUnit.SECONDS)) channel.abortMigration()
                        break
                    }
                }
            }
            try {
                channel.connect(process,move).use { socket ->
                    // .use preserves the original exception on cancellation
                    // while still waiting for the broker to release its lock.
                    val release=Closeable {
                        draining.countDown()
                        channel.drainMigration(socket,process)
                    }
                    val result=release.use {
                        move?.checkpoint()
                        block(File("/proc/self/fd/"+checkNotNull(channel.directory).fd+"/.").toPath())
                            .also { move?.releasing() }
                    }
                    move?.checkpoint()
                    return result
                }
            } catch(e:Exception) {
                move?.checkpoint()
                throw e
            } finally {
                draining.countDown()
                if(!process.waitFor(8,TimeUnit.SECONDS)) process.destroy()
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
            fun open()=ExternalBulk(app.contentResolver,choice.token,item).openLive(ref,false)
            val channel=LiveChannel(retryHomeOpen { open() },ref,false) {
                // The helper bounds this second descriptor exchange at four seconds.
                Thread.sleep(200)
                retryHomeOpen(longArrayOf(250,500,750)) { open() }
            }
            if(channels.putIfAbsent(item.folder,channel)!=null) {
                channel.close()
                error(LIVE_UNAVAILABLE)
            }
            thread(name="Home mount handshake",isDaemon=true) { channel.serveSession() }
            return channel.ticket
        } catch(_:Exception) { error(LIVE_UNAVAILABLE) }
    }
    fun online(item:Installed)=channels[item.folder]?.online()==true
    fun finish(item:Installed):HomeRelease {
        val channel=channels.remove(item.folder) ?: return HomeRelease.NONE
        return channel.use { it.finish() }
    }
    fun root(item:Installed):File? {
        val channel=channels[item.folder] ?: return null
        val descriptor=channel.directory ?: throw TransferError(LIVE_UNAVAILABLE)
        return File("/proc/self/fd/"+descriptor.fd+"/.")
    }
    fun close(item:Installed) { channels.remove(item.folder)?.close() }
}
