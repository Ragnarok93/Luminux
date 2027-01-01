// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import androidx.core.content.edit
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.WRITE
import java.nio.file.attribute.PosixFileAttributes
import java.nio.file.attribute.PosixFilePermissions
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel

internal enum class ManagedRuntime(val token:String,val label:String,val pkg:String) {
    REEF("reef","Reef","cutefish-reef"),
    WINDOWS("windows","Windows Apps","hangover-wine");

    fun enabledKey(id:String)="$token-enabled-$id"
    fun lastKey(id:String)="$token-last-$id"
}

// Only the Android scheduler may request partial updates. The Store's
// explicit Update all action always covers both managed runtimes.
private enum class UpdatePlan(val operation:String,val debian:Boolean,vararg targets:ManagedRuntime) {
    DEBIAN("debian-update",true),
    REEF("reef-update",false,ManagedRuntime.REEF),
    WINDOWS("windows-update",false,ManagedRuntime.WINDOWS),
    RUNTIMES("runtimes-update",false,ManagedRuntime.REEF,ManagedRuntime.WINDOWS),
    DEBIAN_REEF("debian-reef-update",true,ManagedRuntime.REEF),
    DEBIAN_WINDOWS("debian-windows-update",true,ManagedRuntime.WINDOWS),
    ALL("update",true,ManagedRuntime.REEF,ManagedRuntime.WINDOWS);

    val runtimes=targets.toSet()
}

internal fun validStoreOperation(op:String) = op=="check" || UpdatePlan.entries.any { it.operation==op } ||
    (op.startsWith("install-") && CutefishRequest.valid(op.removePrefix("install-")))

private const val BRAVE_INSTALL="install-brave-browser"
private const val DEB_HANDOFF="luminux-local.deb"
internal const val ARTCRAFT_INSTALL="install-artcraft-"
private val artcraftProgress=Regex("LUMINUX_STORE_ARTCRAFT_(0|[1-9][0-9]?|100)")
private val braveStages=mapOf(
    "LUMINUX_STORE_BRAVE_REPO" to "brave-repo",
    "LUMINUX_STORE_BRAVE_DOWNLOAD" to "brave-download",
    "LUMINUX_STORE_BRAVE_PACKAGE" to "brave-package",
    "LUMINUX_STORE_BRAVE_INSTALL" to "brave-install",
    "LUMINUX_STORE_BRAVE_VERIFY" to "brave-verify"
)

// Preserve the last known stage, including a failure to start the worker.
// Exit 101 covers both network errors and rejected package signatures.
internal fun storeResult(op:String,phase:String,exit:Int):String = when {
    exit==0 -> "done"
    exit==102 -> "space"
    exit==103 -> "busy"
    exit==106 && op.startsWith(ARTCRAFT_INSTALL) -> "artcraft-invalid"
    exit==107 && op.startsWith(DEB_FILE_INSTALL) -> "deb-invalid"
    exit==108 && op.startsWith(DEB_FILE_INSTALL) -> "deb-blocked"
    op==BRAVE_INSTALL -> when(phase) {
        "refresh" -> "brave-refresh-failed"
        "index" -> "brave-index-failed"
        in braveStages.values -> "$phase-failed"
        else -> "brave-start-failed"
    }
    exit==101 -> "offline"
    op=="darling" && exit==104 -> "cancelled"
    op=="darling" && exit==105 -> "expired"
    else -> "failed"
}

// Do not forward arbitrary terminal lines, paths, URLs or package script output
// into the desktop. Bound memory even when a subprocess never emits a newline.
internal fun readStoreProgress(input:InputStream,emit:(String)->Unit) {
    val bytes=ByteArray(8192)
    val line=StringBuilder()
    while(true) {
        val count=input.read(bytes)
        if(count<0) return
        for(i in 0 until count) {
            val c=bytes[i].toInt().toChar()
            if(c=='\n') {
                when(val marker=line.toString()) {
                    "LUMINUX_STORE_REFRESH" -> emit("refresh")
                    "LUMINUX_STORE_INSTALL" -> emit("install")
                    "LUMINUX_STORE_UPGRADE" -> emit("upgrade")
                    "LUMINUX_STORE_REEF" -> emit("reef")
                    "LUMINUX_STORE_WINDOWS" -> emit("windows")
                    "LUMINUX_STORE_INDEX" -> emit("index")
                    else -> braveStages[marker]?.let(emit) ?: artcraftProgress.matchEntire(marker)?.let {
                        emit("artcraft-"+it.groupValues[1])
                    }
                }
                line.clear()
            } else if(line.length<48) line.append(c)
        }
    }
}

internal fun publishStoreStatus(dir:File,status:String) {
    // Replace the directory entry itself. Never truncate a guest-chosen file.
    val tmp=dir.toPath().resolve(".store-"+UUID.randomUUID())
    val output=Files.newOutputStream(tmp,CREATE_NEW,WRITE)
    try {
        output.use { it.write(status.toByteArray()) }
        Files.move(tmp,dir.toPath().resolve("luminux-store.status"),ATOMIC_MOVE,REPLACE_EXISTING)
    } finally { Files.deleteIfExists(tmp) }
}

// Native preparation and the one simulated-root commit share a private
// archive directory. A failed phase never starts another worker.
internal suspend fun executeStorePlan(cmd:Command,run:suspend (Command)->Int):Int {
    val apply=cmd.applyPackages
    if(apply!=null) check(cmd.mode==Mode.CHROOT && cmd.lease!=null &&
        apply.mode==Mode.PROOT && apply.aptStage==cmd.aptStage && apply.lease==null)
    val status=run(cmd)
    if(status!=0 || apply==null) return status
    if(cmd.lease?.channel?.isOpen!=true) return 125
    return run(apply)
}

// Claim only the desktop's disposable copy. Keep the original path and all
// package reads in the guest, which makes its own digest-verified snapshot.
internal fun claimLocalDeb(session:File,stage:File,op:String):Boolean {
    if(!op.startsWith(DEB_FILE_INSTALL) || !validStoreOperation(op)) return false
    val digest=op.removePrefix(DEB_FILE_INSTALL)
    val source=session.toPath().resolve("luminux-deb-$digest.deb")
    val target=stage.toPath().resolve(DEB_HANDOFF)
    val permissions=PosixFilePermissions.fromString("rw-------")
    return try {
        if(!Files.isDirectory(session.toPath(),NOFOLLOW_LINKS)) return false
        val file=Files.readAttributes(source,PosixFileAttributes::class.java,NOFOLLOW_LINKS)
        if(!file.isRegularFile || file.size() !in 1L..(2L*1024*1024*1024) || file.permissions()!=permissions)
            return false
        // On Linux rename cannot replace a regular file with a directory.
        // Reserve the slot first so a racing directory cannot enter cleanup.
        Files.createFile(target)
        Files.move(source,target,ATOMIC_MOVE,REPLACE_EXISTING)
        val moved=Files.readAttributes(target,PosixFileAttributes::class.java,NOFOLLOW_LINKS)
        moved.isRegularFile && moved.fileKey()==file.fileKey() && moved.size()==file.size() &&
            moved.permissions()==permissions
    } catch(_:IOException) { false }
}

private suspend fun runStoreJob(app:Context,item:Installed,session:File,op:String,emit:(String)->Unit,native:Boolean=false):Int {
    val mode=if(native) Mode.CHROOT else Mode.PROOT
    val cmd=plan(app,item,Task.INSTALL,"",LaunchOptions(mode,environment=DesktopEnvironment.CUTEFISH,
        nativeApt=native),storeOp=op)
    val dir=checkNotNull(cmd.aptStage)
    var result=-1
    var cache:AptCache?=null
    try {
        check(cmd.mode==mode && cmd.screen==null && (cmd.lease!=null)==native)
        if(op.startsWith(DEB_FILE_INSTALL)) {
            check(!native && cmd.applyPackages==null)
            if(!claimLocalDeb(session,dir,op)) return 107
        } else if(op!="check" && op!=BRAVE_INSTALL && !op.startsWith(ARTCRAFT_INSTALL))
            cache=runCatching { AptCache(app,dir,item).also { it.start() } }.getOrNull()
        result=executeStorePlan(cmd) { phase ->
            val builder=ProcessBuilder(phase.args).directory(app.filesDir).redirectErrorStream(true)
            builder.environment().apply {
                clear()
                for(pair in phase.env) put(pair.substringBefore('='),pair.substringAfter('='))
                if(!native && cache!=null) put("LUMINUX_APT_CACHE","1")
            }
            val process=builder.start()
            try {
                process.outputStream.close()
                coroutineScope {
                    val output=launch(Dispatchers.IO) {
                        runCatching { process.inputStream.use { readStoreProgress(it,emit) } }
                    }
                    // An upgrade can already be replacing system libraries.
                    // Let dpkg finish after logout and keep draining output.
                    val status=process.waitFor()
                    output.join()
                    status
                }
            } finally {
                if(process.isAlive) process.destroyForcibly().waitFor()
                process.inputStream.close()
            }
        }
        return result
    } finally {
        runCatching { cmd.lease?.close() }
        runCatching { cache?.finish(result==0) }
        runCatching {
            // Unlink a rejected handoff without traversing it, even if a
            // symlink raced the move or the guest failed to start.
            if(op.startsWith(DEB_FILE_INSTALL)) Files.deleteIfExists(dir.toPath().resolve(DEB_HANDOFF))
            removeTree(dir)
        }
    }
}

// One queue per live installation. Only the app can enable background changes.
// All state transitions run on the main thread. I/O has its own private /tmp.
internal class LiveStore(app:Context,item:Installed,dir:File,
    private val clock:()->Long=System::currentTimeMillis,
    private val nativeDesktop:Boolean=false,
    private val executeNative:suspend (String,(String)->Unit)->Int={ op,emit -> runStoreJob(app,item,dir,op,emit,true) },
    private val execute:suspend (String,(String)->Unit)->Int={ op,emit ->
        if(op=="darling") prepareDarling(app,item,dir,emit) else runStoreJob(app,item,dir,op,emit)
    }
) {
    private val installation=item
    fun supportsNative(op:String)=nativeDesktop && installation.canUseNativeApt(Task.INSTALL,op)
    private val prefs=app.getSharedPreferences("cutefish-updates",Context.MODE_PRIVATE)
    private val key=item.folder.name
    private val last="last-$key"
    private val markers=ManagedRuntime.entries.associateWith {
        File(item.folder,"rootfs/var/lib/luminux-${it.token}/managed")
    }
    private fun isDue(runtime:ManagedRuntime)=prefs.getBoolean(runtime.enabledKey(key),true) &&
        due(clock(),prefs.getLong(runtime.lastKey(key),0))
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.Main.immediate)
    private val out=Channel<String>(Channel.CONFLATED)
    private val writer=scope.launch(Dispatchers.IO,start=CoroutineStart.LAZY) {
        for(status in out) runCatching { publishStoreStatus(dir,status) }
    }
    private var schedule:Job?=null
    private var work:Job?=null
    private var onlyDownloading=false
    private var prompt:String?=null
    private var serial=0L
    private var stopped=false
    private var enabled=prefs.getBoolean(key,false)
    var busy by mutableStateOf(false)
        private set

    private fun report(op:String,phase:String) {
        writer.start()
        out.trySend("${++serial} $op $phase "+(if(enabled) "on" else "off")+"\n")
    }

    fun start(ready:()->Boolean) {
        if(stopped || schedule!=null) return
        report("none","idle")
        schedule=scope.launch {
            delay(15_000)
            while(isActive) {
                if(ready() && prompt==null && !busy) {
                    val candidates=ManagedRuntime.entries.filter(::isDue)
                    val installed=withContext(Dispatchers.IO) {
                        candidates.filter { runtime ->
                            val marker=markers.getValue(runtime)
                            Files.isRegularFile(marker.toPath(),java.nio.file.LinkOption.NOFOLLOW_LINKS) &&
                                due(clock(),marker.lastModified())
                        }
                    }
                    // A prompt, a manual update or a change in preferences can
                    // happen while accessing the filesystem off the UI thread.
                    if(!stopped && ready() && prompt==null && !busy) {
                        val debian=enabled && due(clock(),prefs.getLong(last,0))
                        val targets=installed.filter(::isDue).toSet()
                        UpdatePlan.entries.firstOrNull { it.debian==debian && it.runtimes==targets }
                            ?.let { run(it.operation) }
                    }
                }
                delay(15*60_000L)
            }
        }
    }

    fun prompt(op:String) {
        if(stopped || busy) return
        prompt=op
        report(op,"confirm")
    }

    fun cancelPrompt(op:String) {
        if(prompt!=op) return
        prompt=null
        report(op,"cancelled")
    }

    fun submit(action:CutefishRequest.PackageAction,native:Boolean=false) {
        if(stopped || busy) return
        val op=action.operation
        if(native && !supportsNative(op)) return
        if((native || action!=CutefishRequest.Maintenance.CHECK) && prompt!=op) return
        prompt=null
        when(action) {
            CutefishRequest.Maintenance.ENABLE, CutefishRequest.Maintenance.DISABLE -> {
                enabled=action==CutefishRequest.Maintenance.ENABLE
                prefs.edit { putBoolean(key,enabled) }
                report(op,"done")
                if(enabled) run(UpdatePlan.DEBIAN.operation)
            }
            else -> run(op,native)
        }
    }

    private fun run(operation:String,native:Boolean=false) {
        check(operation=="darling" || validStoreOperation(operation))
        busy=true
        onlyDownloading=operation=="darling"
        val plan=UpdatePlan.entries.firstOrNull { it.operation==operation }
        val op=if(plan?.debian==true) "update" else operation
        val now=clock()
        prefs.edit {
            if(plan?.debian==true) putLong(last,now)
            for(runtime in ManagedRuntime.entries)
                if(plan?.runtimes?.contains(runtime)==true || operation=="install-${runtime.pkg}")
                    putLong(runtime.lastKey(key),now)
        }
        val initial=if(op.startsWith(DEB_FILE_INSTALL)) "verify" else "refresh"
        report(op,initial)
        work=scope.launch {
            var phase=if(op==BRAVE_INSTALL) "start" else initial
            val exit=try {
                withContext(Dispatchers.IO) {
                    val worker=if(native) executeNative else execute
                    worker(operation) { step ->
                        if(step!=phase && (op==BRAVE_INSTALL || step !in braveStages.values) &&
                            (op.startsWith(ARTCRAFT_INSTALL) || !step.startsWith("artcraft-"))) {
                            phase=step
                            scope.launch { if(busy) report(op,step) }
                        }
                    }
                }
            } catch(_:Exception) { -1 }
            report(op,storeResult(op,phase,exit))
            onlyDownloading=false
            busy=false
        }
    }

    fun stopScheduling() {
        stopped=true
        schedule?.cancel()
        // Unlike dpkg, the optional download can always be discarded.
        if(onlyDownloading) work?.cancel()
    }

    suspend fun finish() {
        stopScheduling()
        work?.join()
        out.close()
        if(writer.isActive) writer.join()
        scope.cancel()
    }

    companion object {
        internal fun due(now:Long,last:Long)=last<=0L || now<last || now-last>=86_400_000L
    }
}
