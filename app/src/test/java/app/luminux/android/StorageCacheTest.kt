// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.content.SharedPreferences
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

    @Test fun darlingSharesOnlyVerifiedArchiveCopiesAndPublishesAtomically() {
        val archive=ImageSpec("macho.tar.xz","fixture","",pin,3,0)
        val cache=create()
        val parent=temp.newFolder()
        val first=temp.newFolder()
        val second=temp.newFolder()
        val progress=mutableListOf<String>()
        fun stage(session:File,spec:ImageSpec,body:String) {
            stageDarlingArchives(parent,session,cache,listOf(spec),
                { _,accept -> accept(body.byteInputStream()) },{},progress::add)
        }
        stage(first,archive,"abc")
        stage(second,archive,"bad") // Requires a verified cache hit.
        val name="luminux-darling/macho.tar.xz"
        val a=File(first,name)
        val b=File(second,name)
        assertFalse(Files.isSameFile(a.toPath(),b.toPath()))
        assertTrue(a.delete())
        assertEquals("abc",b.readText())
        assertTrue("download100" in progress)
        val third=temp.newFolder()
        assertThrows(IllegalArgumentException::class.java) { stage(third,archive.copy(sha="0".repeat(64)),"bad") }
        assertFalse(File(third,"luminux-darling").exists())
        assertThrows(CancellationException::class.java) {
            stageDarlingArchives(parent,third,cache,listOf(archive),{ _,_ -> fail() },
                { throw CancellationException() },{})
        }
        assertTrue(parent.list()!!.isEmpty())
        Files.createSymbolicLink(File(third,"luminux-darling").toPath(),second.toPath())
        assertThrows(IllegalStateException::class.java) { stage(third,archive,"abc") }
        assertEquals("abc",b.readText())
    }

    @Test fun storageFollowsTheInstallationAcrossRestartsAndRuntimeChanges() {
        val app = RuntimeEnvironment.getApplication()
        val base = temp.newFolder()
        val tree = "content://example.documents/tree/usb%3Amovies"
        val registry = Registry(base)
        fun install(mode:Mode, size:Int, location:String) =
            registry.install(cutefishBase,mode,cacheGB=size,bulk=location) {
                assertTrue(File(it,"rootfs").mkdir())
                1L to cutefishBase.sha
            }
        assertThrows(IllegalArgumentException::class.java) { install(Mode.PROOT,3,tree) }
        install(Mode.PROOT,2,tree)
        install(Mode.CHROOT,16,"")
        val a = registry.list().single { it.mode==Mode.PROOT }
        val b = registry.list().single { it.mode==Mode.CHROOT }
        assertEquals(tree,selectedBulk(app,a))
        assertEquals("",selectedBulk(app,b))
        assertEquals(2,StorageCache(app,a).snapshot().limitGB)
        assertEquals(16,StorageCache(app,b).snapshot().limitGB)
        fun marker(item:Installed) = File(item.folder,"downloads/" + "a".repeat(64) + ".cache")
        marker(a).writeText("first")
        marker(b).writeText("second")
        setBulk(app,a,"")
        setBulk(app,b,tree)
        StorageCache(app,a).setLimit(12)
        StorageCache(app,a).clear()
        assertFalse(marker(a).exists())
        assertEquals("second",marker(b).readText())
        val reopened = Registry(base).list()
        val first = reopened.single { it.folder==a.folder }.copy(mode=Mode.CHROOT)
        val second = reopened.single { it.folder==b.folder }
        assertEquals("",selectedBulk(app,first))
        assertEquals(tree,selectedBulk(app,second))
        assertEquals(12,StorageCache(app,first).snapshot().limitGB)
        assertEquals(16,StorageCache(app,second).snapshot().limitGB)
    }

    @Test fun olderInstallationsKeepThePreviousLimitAfterNewDefaultsAreChosen() {
        val app = RuntimeEnvironment.getApplication()
        val base = temp.newFolder()
        val registry = Registry(base)
        registry.install(cutefishBase,Mode.PROOT) {
            assertTrue(File(it,"rootfs").mkdir())
            1L to cutefishBase.sha
        }
        val image = File(registry.list().single().folder,"image.properties")
        image.writeText(image.readLines().filterNot {
            it.startsWith("cacheGB=") || it.startsWith("bulkTree=")
        }.joinToString("\n"))
        StorageCache(app).setLimit(6)
        assertEquals(6,defaultCacheLimit(app))
        setDefaultCacheLimit(app,16)
        assertEquals(6,legacyCacheLimit(app))
        assertEquals(6,StorageCache(app).snapshot().limitGB)
        val upgraded = Registry(base,legacyCacheLimit(app)).list().single()
        assertEquals(6,StorageCache(app,upgraded).snapshot().limitGB)
        assertEquals("",selectedBulk(app,upgraded))
        assertEquals(16,defaultCacheLimit(app))
    }

    @Test fun changingTheDefaultDoesNotTrimLegacyDownloadsAtStartup() {
        val app=RuntimeEnvironment.getApplication()
        val shared=StorageCache(app)
        shared.setLimit(8)
        val archive=File(app.cacheDir,"luminux-downloads-v1/"+"c".repeat(64)+".cache")
        RandomAccessFile(archive,"rw").use { it.setLength(2_000_000_001L) }
        setDefaultCacheLimit(app,2)
        StorageCache(app).prepare()
        assertTrue(archive.exists())
        assertEquals(2,defaultCacheLimit(app))
        assertEquals(8,legacyCacheLimit(app))
        shared.clear()
        assertEquals(2,defaultCacheLimit(app))
    }

    @Test fun failedCommitsRollBackThePublishedStorageSelection() {
        val prefs=RuntimeEnvironment.getApplication().getSharedPreferences(temp.root.name,Context.MODE_PRIVATE)
        prefs.edit().putString("bulkTree","original").apply()
        val edit=prefs.edit().putString("bulkTree","new")
        val failed=object:SharedPreferences.Editor by edit {
            override fun commit():Boolean {
                edit.apply()
                return false
            }
        }
        assertThrows(IllegalStateException::class.java) {
            checkedSave(failed,prefs.edit().putString("bulkTree","original"))
        }
        assertEquals("original",prefs.getString("bulkTree",""))
    }

    @Test fun seedingAPinnedImageNeverEvictsTheOtherSystemsDownloads() {
        val cache = create()
        assertTrue(cache.store("image", input, 3, pin))
        assertTrue(cache.store("package", input, 3, pin))
        val output = File(temp.root, "staged")
        free = 128*MIB
        assertFalse(cache.restore("image",output,3,pin,seed=true))
        assertEquals(2,cache.snapshot().entries)
        free += MIB
        assertFalse(cache.restore("image",output,3,"0".repeat(64),seed=true))
        assertTrue(cache.restore("image",output,3,pin,seed=true))
        assertEquals("abc",output.readText())
        assertEquals(2,cache.snapshot().entries)
        assertEquals(0L,cache.snapshot().hits)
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
