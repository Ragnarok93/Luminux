// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.io.*
import java.nio.file.Files
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.util.Random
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
class HomeStorageTest {
    @get:Rule val temp=TemporaryFolder()
    private val app get()=RuntimeEnvironment.getApplication()

    private class Drive(val folder:File):HomeDisk {
        var online=true
        var truncate=false
        var fail=false
        fun checkDrive() { if(!online) throw IOException("Drive removed") }
        override fun create(name:String):OutputStream {
            checkDrive()
            val dest=File(folder,name)
            val stream=Files.newOutputStream(dest.toPath(),CREATE_NEW)
            return object:OutputStream() {
                override fun write(b:Int) { if(fail) throw IOException(); stream.write(b) }
                override fun write(b:ByteArray,off:Int,len:Int) {
                    checkDrive()
                    if(fail) throw IOException("Full")
                    stream.write(b,off,len)
                }
                override fun close() {
                    stream.close()
                    if(truncate) RandomAccessFile(dest,"rw").use { it.setLength(10) }
                }
            }
        }
        override fun read(name:String):InputStream {
            checkDrive()
            return File(folder,name).inputStream()
        }
        override fun remove(name:String) {
            checkDrive()
            File(folder,name).delete()
        }
    }

    private fun installation(mode:Mode=Mode.PROOT)=Installed(temp.newFolder(),"Linux",mode,0,"guest").also {
        File(it.folder,"rootfs/home/luminux").mkdirs()
    }

    @Test fun movesEntireHomeAndRestoresWithoutFollowingLinuxLinks() {
        val item=installation()
        val source=File(item.folder,"rootfs/home/luminux")
        val c=File(source,".local/share/luminux-windows/prefix/drive_c/app.exe")
        c.parentFile!!.mkdirs()
        c.writeText("user app")
        c.setExecutable(true,true)
        val link=File(source,".local/share/luminux-windows/prefix/z:")
        Files.createSymbolicLink(link.toPath(),File("/").toPath())
        val settings=File(source,".config/cutefish/dock.conf")
        settings.parentFile!!.mkdirs()
        settings.writeText("Position=Left")
        val appData=File(source,"Applications/Office.app/Contents/Resources/Δ")
        appData.parentFile!!.mkdirs()
        appData.writeText("user data")
        val empty=File(source,"Documents/Empty folder")
        empty.mkdirs()
        val sys=File(item.folder,"rootfs/usr/bin/test").apply { parentFile!!.mkdirs();writeText("system") }
        val hard=File(source,"shortcut")
        Files.createLink(hard.toPath(),c.toPath())
        val drive=Drive(temp.newFolder())
        val other=Drive(temp.newFolder())
        val second=installation(Mode.CHROOT)
        fun storage()=HomeStorage(item.folder,storagePreferences(app,item)) { token,_ ->
            if(token=="usb") drive else other
        }
        storage().move("usb")
        assertFalse(source.exists())
        assertEquals("usb",homeSelection(app,item).token)
        assertEquals("",homeSelection(app,second).token)
        assertEquals("system",sys.readText())
        assertFalse(drive.folder.listFiles()!!.single().readBytes().decodeToString().contains("Position=Left"))
        StorageCache(app,item).clear()
        storage().start()
        assertTrue(empty.isDirectory)
        assertEquals("user data",appData.readText())
        assertEquals("Position=Left",settings.readText())
        assertTrue(c.canExecute())
        assertTrue(Files.isSameFile(c.toPath(),hard.toPath()))
        assertEquals("/",Files.readSymbolicLink(link.toPath()).toString())
        settings.writeText("Position=Right")
        storage().move("sd")
        assertFalse(source.exists())
        assertEquals("sd",homeSelection(app,item).token)
        storage().move("")
        assertEquals("Position=Right",settings.readText())
        assertEquals("",homeSelection(app,item).token)
        assertEquals("user app",c.readText())
    }

    @Test fun interruptedSaveOrMissingDriveNeverOpensAnEmptyHomeOrDiscardsNewWork() {
        val item=installation(Mode.CHROOT)
        val drive=Drive(temp.newFolder())
        fun storage()=HomeStorage(item.folder,storagePreferences(app,item)) { _,_ -> drive.apply { checkDrive() } }
        val doc=File(item.folder,"rootfs/home/luminux/document").apply { writeText("before") }
        setBulk(app,item,"old-transfer")
        assertFalse(homeSelection(app,item).needsSave)
        drive.truncate=true
        assertThrows(IllegalStateException::class.java) { storage().move("usb") }
        assertEquals("before",doc.readText())
        assertEquals("",homeSelection(app,item).token)
        drive.truncate=false
        storage().move("usb")
        val previous=drive.folder.listFiles()!!.single()
        drive.online=false
        assertThrows(IllegalStateException::class.java) { storage().start() }
        assertFalse(doc.parentFile!!.exists())
        drive.online=true
        storage().start()
        doc.writeText("after")
        drive.fail=true
        assertThrows(IllegalStateException::class.java) { storage().move("usb") }
        assertTrue(previous.isFile)
        assertEquals("after",doc.readText())
        drive.fail=false
        storage().start()
        assertEquals("after",doc.readText())
        storage().move("usb")
        assertFalse(previous.exists())
        storage().start()
        assertEquals("after",doc.readText())
        drive.online=false
        storage().move("")
        assertEquals("after",doc.readText())
    }

    @Test fun encryptedPartsRoundTripAndTamperingFailsBeforePublication() {
        val drive=Drive(temp.newFolder())
        val src=temp.newFolder()
        val data=ByteArray(2*1024*1024+8).also { Random(7).nextBytes(it) }
        File(src,"large").writeBytes(data)
        val image=saveHome(src.toPath(),drive,153600)
        assertTrue(image.parts>10)
        val restored=File(temp.root,"restored")
        loadHome(restored.toPath(),drive,image)
        assertArrayEquals(data,File(restored,"large").readBytes())
        removeTree(restored)
        RandomAccessFile(File(drive.folder,image.part(6)),"rw").use {
            val first=it.read()
            it.seek(0)
            it.write(first xor 255)
        }
        assertThrows(IOException::class.java) { loadHome(restored.toPath(),drive,image) }
        assertFalse(restored.exists())
        assertArrayEquals(data,File(src,"large").readBytes())
    }

    @Test fun refusesSymlinkHomeAndLeavesItsTargetUntouched() {
        val item=installation()
        val parent=File(item.folder,"rootfs/home")
        removeTree(parent)
        val victim=temp.newFolder()
        val doc=File(victim,"luminux/data").apply {parentFile!!.mkdirs();writeText("untouched")}
        Files.createSymbolicLink(parent.toPath(),victim.toPath())
        val volume=HomeStorage(item.folder,storagePreferences(app,item)) { _,_ -> error("No write expected") }
        assertThrows(IllegalStateException::class.java) { volume.move("usb") }
        assertEquals("untouched",doc.readText())
    }
}
