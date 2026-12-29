// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import java.io.File
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import kotlinx.coroutines.runBlocking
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
class AptCacheTest {
    @get:Rule val temp = TemporaryFolder()
    private val pin = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    private val name = "libfoo+1_2%3a3.4~deb13u2-1_arm64.deb"
    private val line = "'https://example.org/pool/foo.deb' $name 3 SHA256:$pin"

    private fun read(file:File,consume:(InputStream,Long)->Boolean):Boolean {
        val path = file.toPath()
        if (!Files.isRegularFile(path,NOFOLLOW_LINKS) || Files.getAttribute(path,"unix:nlink",NOFOLLOW_LINKS) != 1)
            return false
        return Files.newInputStream(path,NOFOLLOW_LINKS).use { consume(it,file.length()) }
    }

    private fun cache() = StorageCache(temp.newFolder(),RuntimeEnvironment.getApplication()
        .getSharedPreferences(temp.root.name, Context.MODE_PRIVATE),free={ 2048*MIB },readFile=::read)

    @Test fun planUsesOnlyBoundedArm64ArchivesWithStrongHashes() {
        val all = "example-data_3-1_all.deb"
        assertEquals(listOf(AptArchive(name,3,pin),AptArchive(all,3,pin)),aptArchives(
            "Reading package lists...\n$line\n$line\n" + line.replace(name,all).replace("https:","http:")))
        for (bad in listOf("../$name", "/tmp/$name", "bin/$name", "foo", "foo_1_amd64.deb",
                           "foo_1_arm64.deb.tmp","bad ;foo_2_all.deb"))
            assertTrue(aptArchives(line.replace(name,bad)).isEmpty())
        assertTrue(aptArchives(line.replace("SHA256:","MD5Sum:")).isEmpty())
        assertTrue(aptArchives(line.dropLast(1)).isEmpty())
        assertTrue(aptArchives(line.replace(" 3 "," 9999999999 ")).isEmpty())
        assertTrue(aptArchives(line + "\n" + line.replace(pin,"f".repeat(64))).isEmpty())
    }

    @Test fun successfulDownloadIsReusedOnlyForCurrentHash() = runBlocking {
        val cache = cache()
        val first = temp.newFolder()
        File(first,"luminux-cache-1.plan").writeText(line)
        val download = AptExchange(first,cache,::read)
        download.stage(1)
        assertFalse(File(first,name).exists())
        File(first,name).writeText("abc")
        download.remember()
        assertEquals(1,cache.snapshot().entries)
        val second = temp.newFolder()
        val reuse = AptExchange(second,cache,::read)
        File(second,"luminux-cache-1.plan").writeText(line.replace(pin,"0".repeat(64)))
        reuse.stage(1)
        assertFalse(File(second,name).exists())
        File(second,"luminux-cache-2.plan").writeText(line)
        reuse.stage(2)
        assertEquals("abc",File(second,name).readText())
        cache.clear()
        assertEquals("abc",File(second,name).readText())
    }

    @Test fun nightlyRoundReusesVerifiedCutefishArchiveAndReportsActualBytes() = runBlocking {
        val cache = cache()
        val deb = "cutefish-compositor_1.0~git20261225101831.1140e12-1+ci20261227215737_arm64.deb"
        val nightly = "'https://download.cutefish.org/debian/pool/$deb' $deb 3 SHA256:$pin"
        val cold = temp.newFolder()
        val miss = AptExchange(cold,cache,::read)
        File(cold,"luminux-cache-1.plan").writeText("Reading package lists...")
        miss.stage(1)
        File(cold,"luminux-cache-2.plan").writeText(nightly)
        miss.stage(2)
        File(cold,deb).writeText("abc")
        miss.remember()
        assertEquals(1,cache.snapshot().entries)
        assertEquals(0L,cache.snapshot().hits)
        val warm = temp.newFolder()
        val reuse = AptExchange(warm,cache,::read)
        File(warm,"luminux-cache-2.plan").writeText(nightly)
        reuse.stage(2)
        assertEquals("abc",File(warm,deb).readText())
        assertEquals(1L,cache.snapshot().hits)
        assertEquals(3L,cache.snapshot().reusedBytes)
    }

    @Test fun storePackagesCanUseAThirdIndependentVerifiedPlan() = runBlocking {
        val cache = cache()
        val store = "featherpad_1.6.1_arm64.deb"
        val archive = line.replace(name,store)
        for(warm in listOf(false,true)) {
            val stage = temp.newFolder()
            val exchange = AptExchange(stage,cache,::read)
            File(stage,"luminux-cache-3.plan").writeText(archive)
            exchange.stage(3)
            val dest = File(stage,store)
            if(warm) assertEquals("abc",dest.readText())
            else {
                assertFalse(dest.exists())
                dest.writeText("abc")
            }
            exchange.remember()
            assertTrue(runCatching { exchange.stage(11) }.isFailure)
        }
        assertEquals(1L,cache.snapshot().hits)
    }

    @Test fun windowsCacheRestoresOnlyVerifiedArm64TarFiles() = runBlocking {
        val cache=cache()
        val archive="hangover_12.0-rc3_arm64.tar"
        for(bad in listOf("../$archive", "hangover_12.0_amd64.tar", "other_12.0_arm64.tar", "$archive.tmp"))
            assertTrue(aptArchives(line.replace(name,bad)).isEmpty())
        for(payload in listOf("bad","abc",null)) {
            val stage=temp.newFolder()
            val exchange=AptExchange(stage,cache,::read)
            File(stage,"luminux-cache-6.plan").writeText(line.replace(name,archive))
            exchange.stage(6)
            val dest=File(stage,archive)
            if(payload==null) assertEquals("abc",dest.readText()) else {
                assertFalse(dest.exists())
                dest.writeText(payload)
            }
            exchange.remember()
        }
        assertEquals(1L,cache.snapshot().hits)
    }

    @Test fun cutefishSetupRestoresWindowsDownloadsAfterReef() = runBlocking {
        val cache=cache()
        val archives=mapOf(8 to "hangover_12.0-rc3_arm64.tar",9 to name,10 to "wine-mono_11.3.0_arm64.tar.xz")
        for(bad in listOf("wine-mono_11.3.0_amd64.tar.xz","wine-mono_11.3.0_arm64.tar","wine-mono_11/3/0_arm64.tar.xz"))
            assertTrue(aptArchives(line.replace(name,bad)).isEmpty())
        for(warm in listOf(false,true)) {
            val stage=temp.newFolder()
            val exchange=AptExchange(stage,cache,::read)
            for((round,archive) in archives) {
                File(stage,"luminux-cache-$round.plan").writeText(line.replace(name,archive))
                exchange.stage(round)
                val dest=File(stage,archive)
                if(warm) assertEquals("abc",dest.readText()) else {
                    assertFalse(dest.exists())
                    dest.writeText("abc")
                }
            }
            exchange.remember()
        }
        assertEquals(3L,cache.snapshot().hits)
    }

    @Test fun reefAndDependencyPlansRestoreOnlyTheirVerifiedPackages() = runBlocking {
        val cache=cache()
        val packages=listOf("cutefish-reef","cutefish-webkit","cutefish-toolkit","7zip")
        for(warm in listOf(false,true)) {
            val stage=temp.newFolder()
            val exchange=AptExchange(stage,cache,::read)
            for((index,pkg) in packages.withIndex()) {
                val round=index+4
                val archive=pkg+"_0.1~git20261228+ci20261229_arm64.deb"
                File(stage,"luminux-cache-$round.plan").writeText(line.replace(name,archive))
                exchange.stage(round)
                val dest=File(stage,archive)
                if(warm) assertEquals("abc",dest.readText()) else {
                    assertFalse(dest.exists())
                    dest.writeText("abc")
                }
            }
            exchange.remember()
        }
        assertEquals(4L,cache.snapshot().hits)
    }

    @Test fun wrongPayloadAndLinkedInputsCannotPopulateOrOverwriteCache() = runBlocking {
        val cache = cache()
        val dir = temp.newFolder()
        val outside = temp.newFile().apply { writeText("abc") }
        val plan = File(dir,"luminux-cache-1.plan")
        plan.writeText(line)
        val exchange = AptExchange(dir,cache,::read)
        exchange.stage(1)
        val archive = File(dir,name)
        archive.writeText("xyz")
        exchange.remember()
        assertEquals(0,cache.snapshot().entries)
        assertTrue(archive.delete())
        Files.createSymbolicLink(archive.toPath(),outside.toPath())
        exchange.remember()
        assertEquals(0,cache.snapshot().entries)
        assertTrue(archive.delete())
        Files.createSymbolicLink(File(dir,"luminux-cache-2.plan").toPath(),plan.toPath())
        val linked = AptExchange(dir,cache,::read)
        linked.stage(2)
        archive.writeText("abc")
        linked.remember()
        assertEquals(0,cache.snapshot().entries)
        assertEquals("abc",outside.readText())
    }
}
