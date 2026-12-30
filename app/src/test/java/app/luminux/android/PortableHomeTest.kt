// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.Paths
import org.junit.Assert.*
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class PortableHomeTest {
    @get:Rule val temp=TemporaryFolder()
    private val usb="portable:ABCD-1024"
    private val card="portable:1111-2222"
    private val drives=mutableMapOf<String,Path>()
    private var selected=""
    private lateinit var folder:Path
    private lateinit var home:Path

    @Before fun setup() {
        folder=temp.newFolder("linux-a").toPath()
        home=Files.createDirectories(folder.resolve("rootfs/home/luminux"))
        drives[usb]=temp.newFolder("usb").toPath()
        drives[card]=temp.newFolder("card").toPath()
    }

    private fun store(publish:(String)->Unit={ selected=it })=
        PortableFolders(folder,"Luminux-a",{ selected },{ drives[it] },publish)

    private fun documents():Path=Paths.get(store().binds()[1].substringBefore(':'))

    @Test fun roundTripUsesTheLiveFilesAndDoesNotCopyOnEachStart() {
        val local=Files.createDirectories(home.resolve("Documents/test")).resolve("data.bin")
        val original=ByteArray(150_000) { it.toByte() }
        Files.write(local,original)
        val settings=Files.createDirectories(home.resolve(".config")).resolve("config")
        Files.write(settings,"unchanged".toByteArray())
        store().move(usb) {}
        assertEquals(usb,selected)
        assertTrue(Files.notExists(local))
        val binds=store().binds()
        assertEquals(List(6) { "-b" },binds.chunked(2).map { it[0] })
        assertEquals(listOf("Documents","Downloads","Music","Movies","Videos","Pictures"),
            binds.chunked(2).map { it[1].substringAfter(":/home/luminux/") })
        val live=documents().resolve("test/data.bin")
        val unrelated=Files.createFile(documents().parent.resolve("extra"))
        assertArrayEquals(original,Files.readAllBytes(live))
        Files.write(live,"new".toByteArray())
        store().move(usb) { fail("Same-volume selection copied data") }
        assertEquals(binds,store().binds())
        assertTrue(Files.notExists(local))
        store().move(card) {}
        assertTrue(Files.notExists(live))
        assertTrue(Files.exists(unrelated))
        val moved=documents().resolve("test/data.bin")
        assertEquals("new",moved.toFile().readText())
        store().move("") {}
        assertTrue(store().binds().isEmpty())
        assertTrue(Files.notExists(moved))
        assertEquals("new",local.toFile().readText())
        assertEquals("unchanged",settings.toFile().readText())
        assertFalse(folder.toFile().list().orEmpty().any { it.startsWith(".portable-") })
    }

    @Test fun activeDriveLossDoesNotRecreateTheDriveAndRemountBindsTheNewPath() {
        store().move(usb) {}
        val session=store()
        val original=bindPath(session.binds()[1])
        val document=Files.write(original.resolve("notes"),byteArrayOf(5,7,9))
        val root=checkNotNull(session.activeRoot)
        assertTrue(session.connected(root))
        val remounted=Files.move(drives.getValue(usb),temp.root.toPath().resolve("remounted"))
        assertFalse(session.connected(root))
        assertFalse(Files.exists(root))
        drives[usb]=remounted
        val fresh=store()
        val next=bindPath(fresh.binds()[1])
        assertNotEquals(original,next)
        assertTrue(fresh.connected(checkNotNull(fresh.activeRoot)))
        assertFalse(session.connected(root))
        assertArrayEquals(byteArrayOf(5,7,9),Files.readAllBytes(next.resolve(document.fileName)))
        assertTrue(Files.notExists(home.resolve("Documents/notes")))
        val receipt=next.parent.resolve("Luminux-volume")
        Files.write(receipt,"other generation".toByteArray())
        assertFalse(fresh.connected(checkNotNull(fresh.activeRoot)))
        assertThrows(IllegalStateException::class.java) { store().binds() }
        assertTrue(Files.isRegularFile(next.resolve("notes")))
    }

    private fun bindPath(bind:String)=Paths.get(bind.substringBefore(':'))

    @Test fun disconnectAndWrongCardFailClosedAndExistingInternalFilesCannotBeHidden() {
        store().move(usb) {}
        val original=documents()
        val mount=drives.remove(usb)!!
        assertThrows(IllegalStateException::class.java) { store().binds() }
        drives[usb]=drives.getValue(card)
        assertThrows(IllegalStateException::class.java) { store().binds() }
        assertEquals(usb,selected)
        drives[usb]=mount
        assertEquals(original,documents())
        val placeholder=home.resolve("Pictures")
        // Each launch protects the empty mount points against missed binds.
        assertFalse(Files.getPosixFilePermissions(placeholder).any { it.name.endsWith("_WRITE") })
        // Simulate a file left by an older version with a writable directory.
        assertTrue(placeholder.toFile().setWritable(true,true))
        val stray=Files.createFile(placeholder.resolve("photo"))
        assertThrows(IllegalStateException::class.java) { store().binds() }
        assertThrows(IllegalStateException::class.java) { store().move("") {} }
        assertTrue(Files.exists(stray))
        assertEquals(usb,selected)
    }

    @Test fun rejectsSymlinksHardLinksAndUnsafeBindSourcesWithoutChangingTheOriginal() {
        val file=Files.createFile(home.resolve("private"))
        val link=Files.createDirectories(home.resolve("Documents")).resolve("link")
        Files.createSymbolicLink(link,file)
        assertThrows(IllegalStateException::class.java) { store().move(usb) {} }
        assertTrue(Files.isSymbolicLink(link))
        Files.delete(link)
        Files.createLink(link,file)
        assertThrows(IllegalStateException::class.java) { store().move(usb) {} }
        assertTrue(Files.isSameFile(link,file))
        Files.delete(link)
        drives[usb]=temp.newFolder("bad:bind").toPath()
        assertThrows(IllegalStateException::class.java) { store().move(usb) {} }
        assertFalse(isPortable("portable:foo:/home/luminux"))
        assertEquals("",selected)
    }

    @Test fun failureBeforeCommitRetainsTheSourceAndRemovesStagedFiles() {
        val local=Files.createDirectories(home.resolve("Pictures")).resolve("img")
        Files.write(local,byteArrayOf(1,2))
        assertThrows(IllegalStateException::class.java) { store().move(usb) { error("cancel") } }
        assertThrows(IllegalStateException::class.java) { store { error("commit") }.move(usb) {} }
        assertEquals("",selected)
        assertArrayEquals(byteArrayOf(1,2),Files.readAllBytes(local))
        assertTrue(drives.getValue(usb).resolve("Luminux-a").toFile().list()!!.isEmpty())
    }

    @Test fun disconnectAfterCommitResumesBeforeNextBind() {
        val local=Files.createDirectories(home.resolve("Documents")).resolve("resume")
        Files.write(local,byteArrayOf(3))
        val mount=drives.getValue(usb)
        assertThrows(IllegalStateException::class.java) {
            store { selected=it; drives.remove(it) }.move(usb) {}
        }
        assertEquals(usb,selected)
        assertTrue(Files.exists(local))
        drives[usb]=mount
        val generation=mount.resolve("Luminux-a").toFile().listFiles()!!.single().toPath()
        val copy=generation.resolve("Documents/resume")
        Files.write(copy,byteArrayOf(4))
        assertThrows(IllegalStateException::class.java) { store().binds() }
        assertArrayEquals(byteArrayOf(3),Files.readAllBytes(local))
        Files.write(copy,byteArrayOf(3))
        assertArrayEquals(byteArrayOf(3),Files.readAllBytes(documents().resolve("resume")))
        assertTrue(Files.notExists(local))
    }

    @Test fun twoInstallationsOnTheSameDriveCannotShareAWorkingDirectory() {
        store().move(usb) {}
        val original=documents()
        val other=temp.newFolder("linux-b").toPath()
        Files.createDirectory(other.resolve("rootfs"))
        var second=""
        val otherStore=PortableFolders(other,"Luminux-b",{ second },{ drives[it] },{ second=it })
        otherStore.move(usb) {}
        Files.createFile(original.resolve("mine"))
        assertTrue(Files.notExists(Paths.get(otherStore.binds()[1].substringBefore(':')).resolve("mine")))
        assertEquals(original,documents())
    }
}
