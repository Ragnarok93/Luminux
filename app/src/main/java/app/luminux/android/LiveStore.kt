// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import androidx.core.content.edit
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.File
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.WRITE
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel

internal fun validStoreOperation(op:String) = op=="check" || op=="update" || op=="reef-update" || op=="debian-update" ||
    (op.startsWith("install-") && CutefishRequest.valid(op.removePrefix("install-")))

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
                when(line.toString()) {
                    "LUMINUX_STORE_REFRESH" -> emit("refresh")
                    "LUMINUX_STORE_INSTALL" -> emit("install")
                    "LUMINUX_STORE_UPGRADE" -> emit("upgrade")
                    "LUMINUX_STORE_REEF" -> emit("reef")
                    "LUMINUX_STORE_INDEX" -> emit("index")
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

private suspend fun runStoreJob(app:Context,item:Installed,op:String,emit:(String)->Unit):Int {
    val cmd=plan(app,item,Task.INSTALL,"",LaunchOptions(Mode.PROOT,environment=DesktopEnvironment.CUTEFISH),storeOp=op)
    val dir=checkNotNull(cmd.aptStage)
    var result=-1
    var cache:AptCache?=null
    try {
        check(cmd.mode==Mode.PROOT && cmd.screen==null && cmd.lease==null)
        val builder=ProcessBuilder(cmd.args).directory(app.filesDir).redirectErrorStream(true)
        builder.environment().apply {
            clear()
            for(pair in cmd.env) put(pair.substringBefore('='),pair.substringAfter('='))
            if(op!="check") {
                cache=runCatching { AptCache(app,dir,item).also { it.start() } }.getOrNull()
                if(cache!=null) put("LUMINUX_APT_CACHE","1")
            }
        }
        val process=builder.start()
        try {
            process.outputStream.close()
            coroutineScope {
                val output=launch(Dispatchers.IO) {
                    runCatching { process.inputStream.use { readStoreProgress(it,emit) } }
                }
                // A slow upgrade may already be replacing system libraries.
                // Keep draining output and let dpkg finish even after logout.
                result=process.waitFor()
                output.join()
            }
        } finally {
            if(process.isAlive) process.destroyForcibly().waitFor()
            process.inputStream.close()
        }
        return result
    } finally {
        runCatching { cache?.finish(result==0) }
        runCatching { removeTree(dir) }
    }
}

// One queue per live installation. Only the app can enable background changes.
// All state transitions run on the main thread. I/O has its own private /tmp.
internal class LiveStore(app:Context,item:Installed,dir:File,
    private val clock:()->Long=System::currentTimeMillis,
    private val execute:suspend (String,(String)->Unit)->Int={ op,emit -> runStoreJob(app,item,op,emit) }
) {
    private val prefs=app.getSharedPreferences("cutefish-updates",Context.MODE_PRIVATE)
    private val key=item.folder.name
    private val last="last-$key"
    private val reefLast="reef-last-$key"
    private val reefMarker=File(item.folder,"rootfs/var/lib/luminux-reef/managed")
    private fun reefEnabled()=prefs.getBoolean("reef-enabled-$key",true)
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.Main.immediate)
    private val out=Channel<String>(Channel.CONFLATED)
    private val writer=scope.launch(Dispatchers.IO,start=CoroutineStart.LAZY) {
        for(status in out) runCatching { publishStoreStatus(dir,status) }
    }
    private var schedule:Job?=null
    private var work:Job?=null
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
                    if(enabled && due(clock(),prefs.getLong(last,0))) run("update",automatic=true)
                    else if(reefEnabled() && due(clock(),prefs.getLong(reefLast,0))) {
                        val installed=withContext(Dispatchers.IO) {
                            Files.isRegularFile(reefMarker.toPath(),java.nio.file.LinkOption.NOFOLLOW_LINKS) &&
                                due(clock(),reefMarker.lastModified())
                        }
                        if(installed && !stopped && ready() && prompt==null && !busy && reefEnabled() &&
                            due(clock(),prefs.getLong(reefLast,0))) run("reef-update")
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

    fun submit(action:CutefishRequest.PackageAction) {
        if(stopped || busy) return
        val op=action.operation
        if(action!=CutefishRequest.Maintenance.CHECK && prompt!=op) return
        prompt=null
        when(action) {
            CutefishRequest.Maintenance.ENABLE, CutefishRequest.Maintenance.DISABLE -> {
                enabled=action==CutefishRequest.Maintenance.ENABLE
                prefs.edit { putBoolean(key,enabled) }
                report(op,"done")
                if(enabled) run("update",automatic=true)
            }
            else -> run(op)
        }
    }

    private fun run(op:String,automatic:Boolean=false) {
        check(validStoreOperation(op))
        busy=true
        val operation=if(op=="update" && automatic && !reefEnabled()) "debian-update" else op
        if(op=="update") prefs.edit { putLong(last,clock()) }
        if(operation=="update" || operation=="reef-update" || operation=="install-cutefish-reef")
            prefs.edit { putLong(reefLast,clock()) }
        report(op,"refresh")
        work=scope.launch {
            var phase="refresh"
            val exit=try {
                withContext(Dispatchers.IO) {
                    execute(operation) { step ->
                        if(step!=phase) {
                            phase=step
                            scope.launch { if(busy) report(op,step) }
                        }
                    }
                }
            } catch(_:Exception) { -1 }
            report(op,when(exit) {
                0 -> "done"
                101 -> "offline"
                102 -> "space"
                103 -> "busy"
                else -> "failed"
            })
            busy=false
        }
    }

    fun stopScheduling() {
        stopped=true
        schedule?.cancel()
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
