// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.content.SharedPreferences
import android.system.Os
import android.system.OsConstants
import java.io.*
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardOpenOption.WRITE
import java.security.MessageDigest
import java.util.concurrent.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

// Startup and plan() can race. Run this once per process under one lock,
// before either path can create a package operation. Never follow symlinks.
internal object PackageStaging {
    private var started = false
    @Synchronized fun recover(parent:File) {
        if(started) return
        started=true
        clean(parent)
    }

    internal fun clean(parent:File) {
        val stageName=Regex("(apt|alpine|darling)-[0-9]{1,20}|apt-[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
        parent.listFiles().orEmpty().filter { stageName.matches(it.name) &&
            Files.isDirectory(it.toPath(),NOFOLLOW_LINKS) }.forEach { runCatching { removeTree(it) } }
    }
}

internal val cacheLimitsGB = listOf(2, 4, 6, 8, 10, 12, 16)
internal const val DEFAULT_CACHE_GB = 8
internal const val CACHE_RESERVE_BYTES = 512L * MIB
internal data class CacheSnapshot(
    val limitGB:Int, val usedBytes:Long, val entries:Int, val freeBytes:Long,
    val hits:Long = 0L, val reusedBytes:Long = 0L
)

private const val BULK_TREE = "bulkTree"
private const val LIMIT = "limitGB"
private const val NEW_SYSTEM_LIMIT = "newSystemLimitGB"

private fun downloadDefaults(context:Context) =
    context.applicationContext.getSharedPreferences("luminux-downloads", Context.MODE_PRIVATE)

internal fun defaultCacheLimit(context:Context):Int = downloadDefaults(context).let {
    it.getInt(NEW_SYSTEM_LIMIT,it.getInt(LIMIT,DEFAULT_CACHE_GB)).takeIf { gb -> gb in cacheLimitsGB } ?: DEFAULT_CACHE_GB
}

// SharedPreferences publishes to memory before reporting disk errors. Restore
// the old in-memory selection on failure so retrying the same choice works.
internal fun checkedSave(change:SharedPreferences.Editor,rollback:SharedPreferences.Editor) {
    try {
        check(change.commit()) { "Could not save storage settings." }
    } catch(failure:Exception) {
        rollback.apply()
        throw failure
    }
}

// Defaults never resize the legacy cache, even on the next startup.
@Synchronized internal fun setDefaultCacheLimit(context:Context,gb:Int) {
    require(gb in cacheLimitsGB)
    val prefs=downloadDefaults(context)
    val rollback=prefs.edit()
    if(prefs.contains(NEW_SYSTEM_LIMIT)) rollback.putInt(NEW_SYSTEM_LIMIT,defaultCacheLimit(context))
    else rollback.remove(NEW_SYSTEM_LIMIT)
    checkedSave(prefs.edit().putInt(NEW_SYSTEM_LIMIT,gb),rollback)
}

// Snapshot the old shared limit exactly once, independently of later defaults.
// Older image.properties files lack an initial limit.
@Synchronized internal fun legacyCacheLimit(context:Context):Int {
    val prefs = downloadDefaults(context)
    val key = "legacyLimitGB"
    if (!prefs.contains(key)) {
        val old=prefs.getInt(LIMIT,DEFAULT_CACHE_GB).takeIf { it in cacheLimitsGB } ?: DEFAULT_CACHE_GB
        prefs.edit().putInt(key,old).apply()
    }
    return prefs.getInt(key,DEFAULT_CACHE_GB)
}

internal fun storagePreferences(context:Context, item:Installed):SharedPreferences =
    context.applicationContext.getSharedPreferences("storage-" + item.folder.name,Context.MODE_PRIVATE)

internal fun selectedBulk(context:Context, item:Installed):String =
    storagePreferences(context,item).getString(BULK_TREE,item.initialBulk).orEmpty()

@Synchronized internal fun setBulk(context:Context, item:Installed, token:String) {
    // Persist the empty token too. It overrides an external setup choice.
    val prefs=storagePreferences(context,item)
    checkedSave(prefs.edit().putString(BULK_TREE,token),prefs.edit().putString(BULK_TREE,prefs.getString(BULK_TREE,null)))
}

private const val HASH_BYTES = 32L
private val entryName = Regex("[0-9a-f]{64}\\.cache")
private fun ByteArray.hexDigest() = joinToString("") { "%02x".format(it) }
private fun sha() = MessageDigest.getInstance("SHA-256")

// Package staging may be writable by Linux. Inspect the opened descriptor, never
// follow a link or block on a FIFO, and never hard-link cached data to a guest.
internal fun readCacheInput(file:File, read:(InputStream,Long)->Boolean):Boolean {
    if (!Files.isRegularFile(file.toPath(), NOFOLLOW_LINKS)) return false
    val fd = Os.open(file.path, OsConstants.O_RDONLY or OsConstants.O_NOFOLLOW or
        OsConstants.O_NONBLOCK or closeOnExecFlag, 0)
    return try {
        val stat = Os.fstat(fd)
        if (!OsConstants.S_ISREG(stat.st_mode) || stat.st_nlink != 1L) false
        else FileInputStream(fd).use { read(it, stat.st_size) }
    } finally { if (fd.valid()) Os.close(fd) }
}

/**
 * App-private, disposable downloads. All operations are blocking. A single lock
 * covers installers, simultaneous mirror workers and Settings. The directory
 * is never mounted in Linux. Its entries are payload || SHA-256(payload).
 * This checksum detects corruption. Catalog pins and the guest package manager
 * remain responsible for authenticity on every use.
 */
internal class StorageCache(
    private val dir:File,
    private val prefs:SharedPreferences,
    private val gb:Long = 1_000_000_000L,
    private val free:()->Long = { dir.usableSpace },
    private val fallbackGB:Int = DEFAULT_CACHE_GB,
    private val readFile:(File,(InputStream,Long)->Boolean)->Boolean = ::readCacheInput
) : AlpineMirror.Cache {
    constructor(context:Context) : this(File(context.applicationContext.cacheDir, "luminux-downloads-v1"),
        downloadDefaults(context))

    // Sibling of rootfs, outside the guest's mounts and Android's reclaimable
    // cacheDir. Staging, commit and removal move the whole installation together.
    constructor(context:Context, item:Installed) : this(File(item.folder,"downloads"),
        storagePreferences(context,item), fallbackGB=item.initialCacheGB)

    private companion object {
        val lock = Any()
        var generation = 0L
        const val HITS = "cacheHits"
        const val REUSED = "reusedBytes"
        val pending = mutableMapOf<SharedPreferences, Reuse>()
    }
    private class Reuse(var hits:Long = 0L, var bytes:Long = 0L)

    // Clients of one installation share a preference file. Save totals in
    // batches so restoring hundreds of packages needs only a few writes.
    // A cleared or already-flushed batch must never overwrite newer counts.
    private fun recordHit(bytes:Long) {
        val batch = pending.getOrPut(prefs) { Reuse() }
        batch.hits++
        batch.bytes += bytes
        if (batch.hits == 1L) {
            CoroutineScope(Dispatchers.IO).launch {
                delay(2_000)
                synchronized(lock) {
                    if (pending[prefs] !== batch) return@synchronized
                    // A failed background save can be retried on the next
                    // snapshot without interrupting the package operation.
                    runCatching { flushHits() }
                }
            }
        }
    }

    private fun flushHits() {
        val batch = pending[prefs] ?: return
        prefs.edit()
            .putLong(HITS, prefs.getLong(HITS,0L) + batch.hits)
            .putLong(REUSED, prefs.getLong(REUSED,0L) + batch.bytes)
            .apply()
        pending.remove(prefs)
    }

    // Avoid scanning the entire directory for every small .apk or .deb.
    private var observed = -1L
    private var used = 0L

    private fun limit() = prefs.getInt(LIMIT, fallbackGB)
        .takeIf { it in cacheLimitsGB } ?: DEFAULT_CACHE_GB

    private fun ensureDir() {
        if (!Files.exists(dir.toPath(), NOFOLLOW_LINKS)) Files.createDirectory(dir.toPath())
        check(Files.isDirectory(dir.toPath(), NOFOLLOW_LINKS)) { "Download cache unavailable." }
    }

    private fun entry(key:String) = File(dir, sha().digest(key.toByteArray()).hexDigest() + ".cache")

    private fun scan():List<File> {
        ensureDir()
        val files = checkNotNull(dir.listFiles()) { "Cannot read download cache." }
        // No writer can be active under this lock. Discard interrupted writes.
        files.filter { it.name.startsWith("save-") && it.name.endsWith(".part") &&
            !Files.isDirectory(it.toPath(), NOFOLLOW_LINKS) }.forEach { Files.deleteIfExists(it.toPath()) }
        val entries = files.filter { entryName.matches(it.name) && Files.isRegularFile(it.toPath(), NOFOLLOW_LINKS) }
        used = entries.sumOf { it.length() }
        observed = generation
        return entries
    }

    private fun room(bytes:Long, reserve:Long, capacity:Long = limit()*gb, keep:File? = null):Boolean {
        if (bytes !in 0..capacity || reserve < 0) return false
        fun enough() = used <= capacity - bytes && free() - reserve >= bytes
        if (generation == observed && enough()) return true
        val entries = scan()
        if (enough()) return true
        // A full cache may contain thousands of small packages. Stat each
        // entry just once when choosing eviction order.
        val oldest = entries.map { it to it.lastModified() }.sortedBy { it.second }
        for ((item, _) in oldest) {
            if (item == keep) continue
            val size = item.length()
            if (Files.deleteIfExists(item.toPath())) {
                used -= size
                observed = ++generation
            }
            if (enough()) return true
        }
        return enough()
    }

    fun snapshot():CacheSnapshot = synchronized(lock) {
        val entries = scan()
        flushHits()
        CacheSnapshot(limit(), used, entries.size, free(), prefs.getLong(HITS,0L), prefs.getLong(REUSED,0L))
    }

    fun setLimit(gb:Int):CacheSnapshot = synchronized(lock) {
        require(gb in cacheLimitsGB)
        val capacity = gb*this.gb
        check(room(0, 0, capacity)) { "Could not reduce the download cache." }
        checkedSave(prefs.edit().putInt(LIMIT,gb),prefs.edit().putInt(LIMIT,limit()))
        snapshot()
    }

    fun clear():CacheSnapshot = synchronized(lock) {
        ++generation
        scan().forEach { Files.deleteIfExists(it.toPath()) }
        pending.remove(prefs)
        prefs.edit().remove(HITS).remove(REUSED).apply()
        snapshot()
    }

    // Cache unavailability is a miss. Cancellation must still stop installation.
    private inline fun optional(create:Boolean=true, block:()->Boolean):Boolean = synchronized(lock) {
        try {
            if (create) ensureDir()
            else if (!Files.isDirectory(dir.toPath(), NOFOLLOW_LINKS)) return@synchronized false
            block()
        } catch (cancel:CancellationException) {
            throw cancel
        } catch (_:Exception) {
            observed = -1
            false
        }
    }

    fun prepare(bytes:Long = 0L) = optional { room(0, 128*MIB + bytes) }

    private fun copy(input:InputStream, out:OutputStream, bytes:Long, progress:(Long)->Unit):ByteArray {
        val hash = sha()
        val buffer = ByteArray(128*1024)
        var done = 0L
        while (done < bytes) {
            if (Thread.currentThread().isInterrupted) throw InterruptedIOException()
            val n = input.read(buffer, 0, minOf(buffer.size.toLong(), bytes - done).toInt())
            if (n <= 0) throw EOFException()
            out.write(buffer, 0, n)
            hash.update(buffer, 0, n)
            done += n
            progress(done)
        }
        return hash.digest()
    }

    fun store(key:String, source:File, maxBytes:Long, sha256:String? = null,
              progress:(Long)->Unit = {}):Boolean = optional {
        if (!Files.isDirectory(source.parentFile!!.toPath(), NOFOLLOW_LINKS)) return@optional false
        val dest = entry(key)
        readFile(source) reading@{ input, size ->
            if (size !in 1..maxBytes || size > limit()*gb - HASH_BYTES) return@reading false
            val old = if (Files.isRegularFile(dest.toPath(), NOFOLLOW_LINKS)) dest.length() else 0L
            val incoming = size + HASH_BYTES
            if (!room(maxOf(0, incoming - old), CACHE_RESERVE_BYTES + minOf(incoming, old), keep = dest)) return@reading false
            val temp = Files.createTempFile(dir.toPath(), "save-", ".part")
            try {
                Files.newOutputStream(temp, WRITE, NOFOLLOW_LINKS).use { out ->
                    val hash = copy(input, out, size, progress)
                    if (input.read() != -1 || (sha256 != null && !hash.hexDigest().equals(sha256, true)))
                        return@reading false
                    out.write(hash)
                }
                Files.move(temp, dest.toPath(), ATOMIC_MOVE, java.nio.file.StandardCopyOption.REPLACE_EXISTING)
                used += incoming - old
                observed = ++generation
                true
            } finally { Files.deleteIfExists(temp) }
        }
    }

    fun restore(key:String, target:File, maxBytes:Long, sha256:String? = null, seed:Boolean = false,
                progress:(Long)->Unit = {}):Boolean = optional(create = !seed) {
        val source = entry(key)
        val parent = target.parentFile!!.toPath()
        if (!Files.isRegularFile(source.toPath(), NOFOLLOW_LINKS) ||
            !Files.isDirectory(parent, NOFOLLOW_LINKS) || Files.exists(target.toPath(), NOFOLLOW_LINKS))
            return@optional false
        readFile(source) reading@{ input, size ->
            val bytes = size - HASH_BYTES
            if (bytes !in 1..maxBytes) return@reading false
            // A new installation can reuse a pinned catalog image. Never
            // evict files from another system to make room for the new one.
            val reserve = 128*MIB + bytes
            if (seed) {
                if (sha256 == null || free() < reserve) return@reading false
            } else if (!room(0, reserve, keep = source)) return@reading false
            val temp = Files.createTempFile(parent, "restore-", ".part")
            try {
                val hash = Files.newOutputStream(temp, WRITE, NOFOLLOW_LINKS).use { copy(input, it, bytes, progress) }
                val saved = ByteArray(HASH_BYTES.toInt())
                DataInputStream(input).readFully(saved)
                if (input.read() != -1 || !MessageDigest.isEqual(saved, hash) ||
                    (sha256 != null && !hash.hexDigest().equals(sha256, true))) {
                    if (!seed) {
                        ++generation
                        Files.deleteIfExists(source.toPath())
                    }
                    return@reading false
                }
                Files.move(temp, target.toPath())
                // Never count checksum trailers, failed lookups, or partial
                // restores. Bookkeeping cannot invalidate a committed file.
                if (!seed) {
                    runCatching { recordHit(bytes) }
                    runCatching { source.setLastModified(System.currentTimeMillis()) }
                }
                true
            } finally { Files.deleteIfExists(temp) }
        }
    }

    override fun restorePackage(key:String, target:File, maxBytes:Long) = restore(key, target, maxBytes)
    override fun storePackage(key:String, source:File, maxBytes:Long, sha256:String) {
        store(key, source, maxBytes, sha256)
    }
}
