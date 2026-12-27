// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import java.io.File
import java.io.RandomAccessFile
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class StorageCacheTest {
    @get:Rule val temp = TemporaryFolder()
    private val dir get() = File(temp.root, "downloads")
    private var free = 2_000*MIB
    private val input by lazy { temp.newFile().apply { writeText("abc") } }
    private val pin = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"

    // A 20-byte test gigabyte makes the 2 GB setting hold one 35-byte entry.
    // Linux NIO stands in for Android's nonblocking open + fstat descriptor check.
    private fun create() = StorageCache(dir, RuntimeEnvironment.getApplication()
        .getSharedPreferences(temp.root.name, Context.MODE_PRIVATE), 20L, { free }) { file, consume ->
        val path = file.toPath()
        if (!Files.isRegularFile(path, NOFOLLOW_LINKS) || Files.getAttribute(path,"unix:nlink",NOFOLLOW_LINKS) != 1)
            false
        else Files.newInputStream(path, NOFOLLOW_LINKS).use { consume(it, file.length()) }
    }

    @Test fun verifiedHitsAreIndependentAndCorruptionFallsBack() {
        val cache = create()
        val output = File(temp.root, "restored")
        assertFalse(cache.store("base", input, 2, pin))
        assertFalse(cache.store("base", input, 3, "0".repeat(64)))
        assertTrue(cache.store("base", input, 3, pin))
        assertFalse(cache.restore("other", output, 3, pin))
        assertFalse(cache.restore("base", output, 2, pin))
        assertTrue(cache.restore("base", output, 3, pin))
        assertEquals("abc", output.readText())
        output.writeText("changed")
        assertFalse(cache.restore("base", output, 3, pin))
        assertEquals("changed", output.readText())
        assertTrue(output.delete())
        assertTrue(cache.restore("base", output, 3, pin))
        assertEquals("abc", output.readText())
        assertTrue(output.delete())
        RandomAccessFile(dir.listFiles()!!.single(), "rw").use { it.write(0) }
        assertFalse(cache.restore("base", output, 3, pin))
        assertFalse(output.exists())
        val activity = cache.snapshot()
        assertEquals(0, activity.entries)
        assertEquals(2L, activity.hits)
        assertEquals(6L, activity.reusedBytes)
    }

    @Test fun countersCombineClientsCountOnlyPayloadAndResetOnClear() {
        val image = create()
        val alpine = create()
        assertTrue(image.store("base", input, 3, pin))
        alpine.storePackage("package", input, 3, pin)
        assertTrue(image.restore("base", File(temp.root, "rootfs"), 3, pin))
        assertTrue(alpine.restorePackage("package", File(temp.root, "one.apk"), 3))
        val stats = create().setLimit(2)
        assertEquals(1, stats.entries)
        assertEquals(2L, stats.hits)
        assertEquals(6L, stats.reusedBytes)
        assertEquals(stats, image.snapshot())

        // Discard both the previous snapshot's persisted counts and any
        // still pending activity from a different worker.
        assertTrue(alpine.store("new", input, 3))
        assertTrue(alpine.restorePackage("new", File(temp.root, "two.apk"), 3))
        val cleared = image.clear()
        assertEquals(CacheSnapshot(2, 0L, 0, free), cleared)
        assertEquals(cleared, alpine.snapshot())
        assertTrue(image.store("after", input, 3))
        assertTrue(image.restore("after", File(temp.root, "after"), 3))
        assertEquals(1L, create().snapshot().hits)
        assertEquals(3L, create().snapshot().reusedBytes)
    }

    @Test fun resizingAndAddingEvictLeastRecentlyUsedAcrossInstances() {
        val cache = create()
        assertEquals(8, cache.snapshot().limitGB)
        assertThrows(IllegalArgumentException::class.java) { cache.setLimit(3) }
        assertTrue(cache.store("one", input, 3))
        assertTrue(cache.store("two", input, 3))
        dir.listFiles()!!.forEach { assertTrue(it.setLastModified(1000L)) }
        assertTrue(cache.restore("one", File(temp.root, "one"), 3))
        val reduced = create().setLimit(2)
        assertEquals(1, reduced.entries)
        assertEquals(35L, reduced.usedBytes)
        assertEquals(2, cache.snapshot().limitGB)
        assertFalse(cache.restore("two", File(temp.root, "miss"), 3))
        assertTrue(cache.store("three", input, 3))
        assertFalse(cache.restore("one", File(temp.root, "evicted"), 3))
        assertTrue(cache.restore("three", File(temp.root, "hit"), 3))
        assertEquals(1, cache.snapshot().entries)
    }

    @Test fun lowSpaceCancellationAndClearPreserveInstalledFiles() {
        val cache = create()
        val home = temp.newFolder("systems").resolve("work").apply { writeText("user data") }
        free = CACHE_RESERVE_BYTES
        assertFalse(cache.store("base", input, 3))
        free += MIB
        assertThrows(CancellationException::class.java) {
            cache.store("base", input, 3) { throw CancellationException() }
        }
        assertTrue(dir.listFiles()!!.isEmpty())
        assertTrue(cache.store("base", input, 3))
        val out = File(temp.root, "restore")
        assertThrows(CancellationException::class.java) {
            cache.restore("base", out, 3) { throw CancellationException() }
        }
        assertEquals(0L, cache.snapshot().hits)
        assertFalse(out.exists())
        assertFalse(temp.root.listFiles()!!.any { it.name.endsWith(".part") })
        val orphan = File(dir, "save-orphan.part").apply { writeText("aborted") }
        val unknown = File(dir, "unrelated").apply { writeText("preserve") }
        Files.createSymbolicLink(File(dir, "save-link.part").toPath(), home.toPath())
        assertEquals(0, cache.clear().entries)
        assertFalse(orphan.exists())
        assertEquals("user data", home.readText())
        assertEquals("preserve", unknown.readText())
        assertEquals("abc", input.readText())
    }

    @Test fun unsafeStagingAndSymlinkedCacheRootAreRejected() {
        val cache = create()
        val alias = Files.createSymbolicLink(File(temp.root, "alias").toPath(), input.toPath()).toFile()
        assertFalse(cache.store("unsafe", alias, 3))
        val link = Files.createLink(File(temp.root, "link").toPath(), input.toPath()).toFile()
        assertFalse(cache.store("unsafe", link, 3))
        assertTrue(link.delete())
        assertTrue(cache.store("safe", input, 3))
        assertFalse(cache.restore("safe", alias, 3))
        assertEquals("abc", input.readText())
        cache.clear()
        assertTrue(dir.delete())
        Files.createSymbolicLink(dir.toPath(), temp.newFolder("home").toPath())
        assertFalse(cache.store("unsafe", input, 3))
        assertThrows(IllegalStateException::class.java) { cache.clear() }
    }

    @Test fun alpinePackagesRequireTheSameFreshRepositorySnapshot() {
        val path = "main/aarch64/demo-1.0-r0.apk"
        assertNull(AlpineMirror.packageKey("main/aarch64/APKINDEX.tar.gz", pin))
        assertNull(AlpineMirror.packageKey(path, null))
        val key = AlpineMirror.packageKey(path, pin)
        val other = AlpineMirror.packageKey(path, "0".repeat(64))
        assertNotNull(key)
        assertNotEquals(key, other)
        val cache = create()
        cache.storePackage(key, input, 3, pin)
        val target = File(temp.root, "demo.apk")
        assertFalse(cache.restorePackage(other, target, 3))
        assertTrue(cache.restorePackage(key, target, 3))
        assertEquals("abc", target.readText())
    }
}
