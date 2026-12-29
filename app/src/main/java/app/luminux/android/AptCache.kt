// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.os.FileObserver
import java.io.DataInputStream
import java.io.File
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel

// APT may trust already-present archives based on length alone. Require a
// current SHA-256 plan and check its digest on both sides of every reuse.
// URLs are never opened or used as keys. Only direct children of the
// operation-specific /tmp can cross into the disposable download cache.
internal data class AptArchive(val name:String, val bytes:Long, val sha:String) {
    val key get() = "apt:$bytes:$sha"
}

// Initial setup reserves 1–3 for Debian and Cutefish, 4–7 for Reef,
// 8–9 for Hangover and its dependencies, and 10 for Wine Mono.
private const val APT_ROUNDS=10

private val aptLine = Regex(
    """'https?://[^\s']{1,4096}' ([a-z0-9][a-z0-9.+-]{0,140}_[a-zA-Z0-9.+%~-]{1,160}_(?:all|arm64)\.deb|hangover_[a-zA-Z0-9.+%~-]{1,100}_arm64\.tar|wine-mono_[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}_arm64\.tar\.xz) ([0-9]{1,10}) SHA256:([a-fA-F0-9]{64})"""
)

internal fun aptArchives(plan:String):List<AptArchive> {
    val archives = linkedMapOf<String,AptArchive>()
    var total = 0L
    for (line in plan.lineSequence()) {
        val (name,size,hash) = aptLine.matchEntire(line)?.destructured ?: continue
        val bytes = size.toLong()
        if (name.length > 255 || bytes !in 1..512*MIB) continue
        val archive = AptArchive(name,bytes,hash.lowercase())
        val existing = archives.put(name,archive)
        if (existing != null && existing != archive) return emptyList()
        if (existing == null) total += bytes
        if (total > 2048*MIB || archives.size > 3072) return emptyList()
    }
    return archives.values.toList()
}

internal class AptExchange(
    private val dir:File,
    private val cache:StorageCache,
    private val readFile:(File,(InputStream,Long)->Boolean)->Boolean = ::readCacheInput
) {
    private val missing = mutableListOf<AptArchive>()

    suspend fun stage(round:Int) {
        require(round in 1..APT_ROUNDS)
        if (!Files.isDirectory(dir.toPath(), NOFOLLOW_LINKS)) return
        var archives = emptyList<AptArchive>()
        readFile(File(dir,"luminux-cache-$round.plan")) { input,size ->
            if (size !in 1..MIB) return@readFile false
            val bytes = ByteArray(size.toInt())
            DataInputStream(input).readFully(bytes)
            archives = aptArchives(bytes.decodeToString())
            true
        }
        for (archive in archives) {
            currentCoroutineContext().ensureActive()
            val dest = File(dir,archive.name)
            if (!cache.restore(archive.key,dest,archive.bytes,archive.sha)) missing += archive
        }
    }

    // Called only after a successful transaction and guest exit. Do not
    // duplicate cache hits or repopulate a cleared cache with those hits.
    fun remember() {
        for (archive in missing) {
            val file = File(dir,archive.name)
            if (Files.isRegularFile(file.toPath(),NOFOLLOW_LINKS) && file.length() == archive.bytes)
                cache.store(archive.key,file,archive.bytes,archive.sha)
        }
    }
}

// Wake only on completed requests. Support separate bootstrap and desktop
// resolutions without keeping a polling thread alive during package installs.
@Suppress("DEPRECATION") // FileObserver(File, ...) requires API 29.
internal class AptCache(app:Context, private val dir:File, item:Installed) : FileObserver(dir.path,FileObserver.CLOSE_WRITE) {
    private val exchange by lazy { AptExchange(dir,StorageCache(app,item)) }
    private val requests = Channel<Int>(APT_ROUNDS)
    private var worker:Job? = null

    override fun onEvent(event:Int,path:String?) {
        val round=path?.removePrefix("luminux-cache-")?.removeSuffix(".go")?.toIntOrNull() ?: return
        if(round in 1..APT_ROUNDS && path=="luminux-cache-$round.go") requests.trySend(round)
    }

    fun start() {
        startWatching()
        worker = CoroutineScope(Dispatchers.IO).launch {
            val served = mutableSetOf<Int>()
            for (round in requests) {
                if (!served.add(round)) continue
                val request = "luminux-cache-$round"
                runCatching { File(dir,"$request.working").createNewFile() }
                try {
                    exchange.stage(round)
                } catch (cancel:CancellationException) {
                    throw cancel
                } catch (_:Exception) {
                    // APT can still download missing files normally.
                }
                runCatching { File(dir,"$request.ready").createNewFile() }
            }
        }
    }

    suspend fun finish(success:Boolean) {
        runCatching { stopWatching() }
        requests.close()
        worker?.cancelAndJoin()
        if (success) exchange.remember()
    }
}
