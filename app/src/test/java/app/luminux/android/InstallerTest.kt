package app.luminux.android

import java.io.*
import java.nio.file.Files
import java.util.concurrent.CancellationException
import java.util.zip.GZIPInputStream
import org.apache.commons.compress.archivers.tar.*
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class InstallerTest {
    @get:Rule val temporary = TemporaryFolder()
    private val base get() = temporary.root
    private fun tar(vararg members:Pair<String,String>):File {
        val f = temporary.newFile()
        TarArchiveOutputStream(f.outputStream()).use { tar ->
            members.forEach { (name,link) ->
                val entry = if (link.isEmpty()) TarArchiveEntry(name)
                    else TarArchiveEntry(name,TarConstants.LF_SYMLINK).apply { linkName=link }
                tar.putArchiveEntry(entry)
                tar.closeArchiveEntry()
            }
        }
        return f
    }
    @Test fun rejectsEscapesAndNeverWritesThroughLinks() {
        val outside = File(base,"outside")
        listOf(tar("../outside" to ""),tar("alias" to "../outside"),
            tar("alias" to "/tmp","alias/file" to ""),tar("x" to "","x" to "")).forEachIndexed { i,f ->
            assertThrows(Exception::class.java) { unpack(f,File(base,"bad$i")) {} }
        }
        assertFalse(outside.exists())
    }
    @Test fun wrongHashAndCancellationFailClosed() {
        val spec=images.first().copy(bytes=3)
        assertThrows(IllegalArgumentException::class.java) {
            stageArchive("abc".byteInputStream(),temporary.newFile(),spec) {}
        }
        assertThrows(CancellationException::class.java) {
            stageArchive("abc".byteInputStream(),temporary.newFile(),spec) { throw CancellationException() }
        }
    }
    @Test fun recoveryPreservesCommittedInstalls() {
        val registry = Registry(base)
        for (mode in Mode.entries) registry.install(images[0],mode) {
            File(it,"rootfs").mkdir()
            1L to images[0].sha
        }
        val previous = registry.list()
        assertEquals(2,previous.size)
        assertThrows(IllegalStateException::class.java) {
            registry.install(images[0],Mode.CHROOT) { error("Root denied") }
        }
        val orphan = File(base,".stage-old").apply { mkdir() }
        Files.createSymbolicLink(File(orphan,"link").toPath(),previous.first().folder.toPath())
        registry.recover()
        assertFalse(orphan.exists())
        assertEquals(previous.toSet(),registry.list().toSet())
    }
    @Test fun runtimeSelectionIsExplicit() {
        val runtime=GuestRuntime(File("/lib"),base)
        for (probe in listOf(false,true)) {
            val rootless=runtime.command(Mode.PROOT,base,probe)
            assertEquals("/lib/libproot.so",rootless.first())
            assertFalse(rootless.contains("su"))
            assertEquals("su",runtime.command(Mode.CHROOT,base,probe).first())
        }
    }

    @Test fun pinnedArm64ArchivesAndCustomImport() {
        for (spec in images) {
            val file=File(base,"download")
            val input=File("build/fixtures/"+spec.sha)
            assertTrue("Missing Actions fixture for ${spec.name}",input.exists())
            assertEquals(spec.sha,stageArchive(input.inputStream(),file,spec) {})
            val root = File(base,spec.name)
            val size=unpack(file,root) {}
            assertTrue(size>0)
            assertTrue(File(root,"bin/sh").canExecute())
            assertTrue(File(root,"etc/os-release").isFile)
            if (spec == images.first()) {
                val custom=ImageSpec("Local","","","",0,0)
                assertEquals(spec.sha,stageArchive(input.inputStream(),file,custom) {})
                assertEquals(size,unpack(file,File(base,"custom")) {})
            }
        }
    }

    @Test fun debianReleaseValidatorsKeepTheArchiveTime() {
        val debian=images.single { it.profile==DesktopProfile.DEBIAN }
        val archive=File("build/fixtures",debian.sha)
        val root=File(base,"debian")
        unpack(archive,root) {}
        val seen=mutableSetOf<String>()
        TarArchiveInputStream(GZIPInputStream(archive.inputStream().buffered())).use { tar ->
            while(true) {
                val entry=tar.nextEntry ?: break
                val name=entry.name.removePrefix("./")
                if(!name.startsWith("var/lib/apt/lists/") || !name.endsWith("_InRelease")) continue
                assertEquals(name,entry.lastModifiedTime.toMillis(),File(root,name).lastModified())
                seen.add(name.substringAfterLast("_dists_"))
            }
        }
        assertTrue(seen.toString(),seen.containsAll(listOf("trixie-updates_InRelease","trixie-security_InRelease")))
    }
}
