// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.ContentProvider
import android.content.ContentValues
import android.database.MatrixCursor
import android.net.Uri
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract as Docs
import android.provider.DocumentsContract.Document
import org.robolectric.shadows.ShadowContentResolver
import java.io.*
import java.nio.file.Files
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.util.Random
import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit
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
    @Test fun interruptedMoveRequiresExplicitRetryAndCancellationClearsTheRequest() {
        val item=installation(Mode.CHROOT)
        val prefs=storagePreferences(app,item)
        val target="usb"
        class ProcessDied:Error()
        assertThrows(ProcessDied::class.java) {
            runHomeMove(prefs,target,HomeMoveControl()) { throw ProcessDied() }
        }
        val paused=homeSelection(app,item)
        assertEquals("",paused.token)
        assertEquals(target,paused.pending)
        assertEquals(HOME_MOVE_PAUSED,paused.error)
        assertFalse(paused.queued)
        val control=HomeMoveControl()
        assertEquals(HOME_CANCELLED,runHomeMove(prefs,target,control) {
            assertTrue(control.cancel())
            control.commit()
        })
        assertEquals(HomeSelection("",null,null),homeSelection(app,item))
        val timeout=HomeMoveControl()
        val reason=runHomeMove(prefs,target,timeout) {
            timeout.timeout()
            timeout.checkpoint()
        }
        assertEquals(timeout.timeoutMessage(),reason)
        assertFalse(homeSelection(app,item).queued)
        assertEquals(target,homeSelection(app,item).pending)
    }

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

    @Test fun matchesEjectionOnlyForTheChosenAndroidVolume() {
        val drive="2356-ABCD"
        val token=Docs.buildTreeDocumentUri("com.android.externalstorage.documents","$drive:my files").toString()
        assertEquals(drive,HomeSelection(token,null,null,true).driveId())
        assertEquals(drive,HomeSelection("portable:$drive",null,null).driveId())
        assertNull(HomeSelection(token,null,null,false).driveId())
        assertNull(HomeSelection(token.replace("com.android.externalstorage.documents","example"),null,null,true).driveId())
        assertTrue(driveMatches(drive,"2356-abcd",null))
        assertTrue(driveMatches(drive,null,"/storage/$drive/"))
        assertFalse(driveMatches(drive,"6543-AAAA","/storage/$drive"))
        assertFalse(driveMatches(drive,null,"/storage/$drive-backup"))
        assertFalse(driveMatches(null,null,"/storage/$drive"))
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
        val library=File(source,".local/lib/example").apply { mkdirs() }
        File(library,"version").writeText("current")
        check(library.setWritable(false,false))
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
        assertFalse(item.folder.listFiles()!!.any { it.name.startsWith(".retired-home-") })
        assertEquals("usb",homeSelection(app,item).token)
        assertEquals("",homeSelection(app,second).token)
        assertEquals("system",sys.readText())
        assertFalse(drive.folder.listFiles()!!.single().readBytes().decodeToString().contains("Position=Left"))
        StorageCache(app,item).clear()
        storage().start()
        assertTrue(empty.isDirectory)
        assertEquals("current",File(library,"version").readText())
        assertFalse(java.nio.file.attribute.PosixFilePermission.OWNER_WRITE in Files.getPosixFilePermissions(library.toPath()))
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

    @Test fun removableDocumentTreeCreatesDistinctHomesAndRoundTripsTheWorkingFiles() {
        val authority="test.luminux.home"
        val tree=Docs.buildTreeDocumentUri(authority,"usb")
        val base=temp.newFolder()
        var loading=false
        val provider=object:ContentProvider() {
            override fun onCreate()=true
            override fun insert(uri:Uri,values:ContentValues?):Uri?=null
            override fun getType(uri:Uri):String?=null
            override fun update(uri:Uri,values:ContentValues?,selection:String?,selectionArgs:Array<out String>?)=0
            override fun delete(uri:Uri,selection:String?,selectionArgs:Array<out String>?)=0
            fun file(uri:Uri)=File(base,Docs.getDocumentId(uri).removePrefix("usb").trimStart('/'))
            override fun query(uri:Uri,projection:Array<out String>?,selection:String?,
                               selectionArgs:Array<out String>?,sortOrder:String?):MatrixCursor {
                val cursor=MatrixCursor(checkNotNull(projection))
                if(uri.lastPathSegment!="children")
                    cursor.addRow(arrayOf<Any>(Document.MIME_TYPE_DIR,Document.FLAG_DIR_SUPPORTS_CREATE))
                else if(loading) cursor.setExtras(Bundle().apply { putBoolean(Docs.EXTRA_LOADING,true) })
                else for(child in file(uri).listFiles().orEmpty())
                    cursor.addRow(arrayOf<Any>("usb/"+child.relativeTo(base).path,child.name,
                        if(child.isDirectory) Document.MIME_TYPE_DIR else "application/octet-stream",child.length()))
                return cursor
            }
            override fun call(method:String,arg:String?,extras:Bundle?):Bundle {
                checkNotNull(extras)
                @Suppress("DEPRECATION") val uri=checkNotNull(extras.getParcelable<Uri>("uri"))
                val result=Bundle()
                when(method) {
                    "android:createDocument" -> {
                        val child=File(file(uri),checkNotNull(extras.getString(Document.COLUMN_DISPLAY_NAME)))
                        if(extras.getString(Document.COLUMN_MIME_TYPE)==Document.MIME_TYPE_DIR) check(child.mkdir())
                        else check(child.createNewFile())
                        result.putParcelable("uri",Docs.buildDocumentUriUsingTree(tree,"usb/"+child.relativeTo(base).path))
                    }
                    "android:deleteDocument" -> check(file(uri).delete())
                    else -> error(method)
                }
                return result
            }
            override fun openFile(uri:Uri,mode:String):ParcelFileDescriptor =
                ParcelFileDescriptor.open(file(uri),ParcelFileDescriptor.parseMode(mode))
        }
        provider.attachInfo(app,android.content.pm.ProviderInfo().apply {
            this.authority="test.luminux.home"
            exported=true
            grantUriPermissions=true
        })
        ShadowContentResolver.registerProviderInternal(authority,provider)
        acquireBulkTree(app,tree)
        // Preserve the 106 legacy document format for upgrade coverage.
        val a=installation()
        val b=installation()
        // A cancelled staging pass can leave a journal entry before
        // either folder exists. Never mistake a partial listing for absence.
        val disk=ExternalBulk(app.contentResolver,tree.toString(),a)
        val unused=LiveRef()
        loading=true
        assertThrows(TransferError::class.java) { disk.discardLive(unused) }
        loading=false
        disk.discardLive(unused)
        assertTrue(base.list()!!.isEmpty())
        val folder=File(base,bulkChild(a))
        check(folder.mkdir())
        disk.discardLive(unused)
        assertTrue(folder.list()!!.isEmpty())
        fun config(item:Installed)=File(item.folder,"rootfs/home/luminux/.profile")
        for(item in listOf(a,b)) {
            config(item).writeText(item.folder.name)
            HomeStorage(app,item).move(tree.toString())
            assertFalse(config(item).exists())
            assertTrue(File(base,bulkChild(item)+"/Home").listFiles()!!.single().length()>0)
        }
        assertEquals(2,base.listFiles()!!.size)
        for(item in listOf(b,a)) {
            HomeStorage(app,item).start()
            assertEquals(item.folder.name,config(item).readText())
            HomeStorage(app,item).move("")
            assertTrue(File(base,bulkChild(item)+"/Home").listFiles()!!.isEmpty())
        }
    }

    private inner class Mounts:LiveVolumes {
        val roots=mutableMapOf<String,File>()
        val volume get()=roots.values.single()
        var corrupt=false
        var failOnClose=0
        var opens=0
        var offline:String?=null
        var afterCreate:(()->Unit)?=null
        override fun <T> mounted(token:String,ref:LiveRef,create:Boolean,block:(java.nio.file.Path)->T):T {
            opens++
            val id=token+"/"+ref.encode()
            if(create) {
                check(roots.put(id,temp.newFolder())==null)
                afterCreate?.invoke()
            }
            val root=roots.getValue(id)
            if(corrupt && !create) File(root,"doc").writeText("damaged")
            // Exercise the same directory descriptor path as the Android broker.
            val result=Files.newDirectoryStream(root.toPath()).use {
                val fd=File("/proc/self/fd").listFiles()!!.first { f ->
                    runCatching { Files.readSymbolicLink(f.toPath())==root.toPath() }.getOrDefault(false)
                }
                block(fd.toPath().resolve("."))
            }
            if(opens==failOnClose) throw IOException("Provider failed on close")
            return result
        }
        override fun discard(token:String,ref:LiveRef) {
            if(token==offline) throw IOException("Drive disconnected during cleanup")
            removeTree(checkNotNull(roots.remove(token+"/"+ref.encode())))
        }
    }

    @Test fun stalledCopyKeepsOriginalAndRequiresExplicitRetry() =
        checkStalledMove(stallOnOpen=false)

    @Test fun stalledOpenAfterCreationKeepsOriginalAndRequiresExplicitRetry() =
        checkStalledMove(stallOnOpen=true)

    private fun checkStalledMove(stallOnOpen:Boolean) {
        val item=installation(Mode.CHROOT)
        val prefs=storagePreferences(app,item)
        val mounts=Mounts()
        fun storage()=HomeStorage(item.folder,prefs,mounts) { _,_ -> error("no snapshots") }
        val source=File(item.folder,"rootfs/home/luminux/doc")
        val data=ByteArray(700_000) { it.toByte() }
        source.writeBytes(data)
        var seconds=0L
        val control=HomeMoveControl { TimeUnit.SECONDS.toNanos(seconds) }
        fun stall() {
            seconds+=89
            assertFalse(control.timeoutIfStalled())
            seconds++
            assertTrue(control.timeoutIfStalled())
        }
        if(stallOnOpen) mounts.afterCreate={
            assertTrue(mounts.volume.list()!!.isEmpty())
            assertEquals(0L,control.snapshot().copied)
            stall()
        }
        val reason=runHomeMove(prefs,"usb",control) {
            storage().move("usb",control) { bytes ->
                assertFalse(stallOnOpen)
                assertTrue(bytes in 1L until data.size.toLong())
                assertEquals(bytes,File(mounts.volume,"doc").length())
                stall()
            }
        }
        assertTrue(control.timedOut)
        assertEquals(control.timeoutMessage(),reason)
        assertFalse(control.timeoutMessage().contains("drive stopped responding",ignoreCase=true))
        val paused=homeSelection(app,item)
        assertEquals(HomeSelection("","usb",reason),paused)
        assertFalse(paused.queued)
        assertNull(prefs.liveRef())
        assertTrue(mounts.roots.isEmpty())
        assertArrayEquals(data,source.readBytes())

        mounts.afterCreate=null
        val retry=HomeMoveControl()
        assertNull(runHomeMove(prefs,checkNotNull(paused.pending),retry) {
            storage().move("usb",retry)
        })
        assertEquals(HomeSelection("usb",null,null,true),homeSelection(app,item))
        assertEquals(data.size.toLong(),retry.snapshot().verified)
        assertArrayEquals(data,File(mounts.volume,"doc").readBytes())
        assertFalse(source.exists())
    }

    @Test fun cancelDuringEitherPassKeepsOriginalAndRetryCanCommit() {
        val item=installation(Mode.CHROOT)
        val mounts=Mounts()
        val prefs=storagePreferences(app,item)
        fun storage()=HomeStorage(item.folder,prefs,mounts) { _,_ -> error("no snapshots") }
        val source=File(item.folder,"rootfs/home/luminux/user")
        val data=ByteArray(700_000) { it.toByte() }
        source.writeBytes(data)
        for(stage in listOf(MoveStage.COPY,MoveStage.VERIFY)) {
            val control=HomeMoveControl()
            assertThrows(CancellationException::class.java) {
                storage().move("usb",control) {
                    if(control.snapshot().stage==stage) assertTrue(control.cancel())
                }
            }
            assertEquals(data.size.toLong(),control.snapshot().total)
            storage().start()
            assertArrayEquals(data,source.readBytes())
            assertTrue(mounts.roots.isEmpty())
            assertNull(prefs.liveRef())
            assertFalse("usb" in storageGrants(prefs))
        }
        val control=HomeMoveControl()
        storage().move("usb",control)
        assertFalse(control.cancel())
        assertEquals(data.size.toLong(),control.snapshot().copied)
        assertEquals(data.size.toLong(),control.snapshot().verified)
        assertArrayEquals(data,File(mounts.volume,"user").readBytes())
        assertFalse(source.exists())
    }

    @Test fun killedBeforePublicationRestoresSourceEvenWhileTargetIsMissing() {
        val item=installation(Mode.CHROOT)
        val mounts=Mounts()
        val prefs=storagePreferences(app,item)
        fun storage()=HomeStorage(item.folder,prefs,mounts) { _,_ -> error("no snapshots") }
        val home=File(item.folder,"rootfs/home/luminux")
        val source=File(home,"note").apply { writeText("original") }
        val control=HomeMoveControl()
        // The drive disappears after the journal hits disk. Reconstruct
        // the state of a killed worker after rename but before key commit.
        assertThrows(CancellationException::class.java) {
            storage().move("usb",control) {
                mounts.offline="usb"
                assertTrue(control.cancel())
            }
        }
        val id=mounts.roots.keys.single().substringAfter('/').substringBefore('|')
        Files.move(home.toPath(),File(item.folder,".home-source-$id").toPath())
        assertTrue("usb" in storageGrants(prefs))
        storage().start()
        assertEquals("original",source.readText())
        assertNull(prefs.liveRef())
        assertTrue("usb" in storageGrants(prefs))
        mounts.offline=null
        repeat(2) { storage().recover() }
        assertTrue(mounts.roots.isEmpty())
        assertFalse("usb" in storageGrants(prefs))
        assertEquals("original",source.readText())
    }

    @Test fun cancellingLiveMovesAndRecoveringAfterCommitNeverDeleteCurrentVolume() {
        val item=installation(Mode.CHROOT)
        val mounts=Mounts()
        val prefs=storagePreferences(app,item)
        fun storage()=HomeStorage(item.folder,prefs,mounts) { _,_ -> error("no snapshots") }
        val source=File(item.folder,"rootfs/home/luminux/note").apply { writeText("precious") }
        storage().move("usb")
        val original=checkNotNull(prefs.liveRef()).encode()
        for(target in listOf("","card")) {
            val control=HomeMoveControl()
            assertThrows(CancellationException::class.java) {
                storage().move(target,control) { assertTrue(control.cancel()) }
            }
            storage().start()
            assertEquals(original,prefs.liveRef()?.encode())
            assertEquals("precious",File(mounts.volume,"note").readText())
            assertFalse(source.exists())
            assertFalse(item.folder.list()!!.any { it.startsWith(".home-return-") })
        }
        mounts.offline="usb"
        storage().move("card")
        val active=checkNotNull(prefs.liveRef()).encode()
        assertNotEquals(original,active)
        assertTrue(storageGrants(prefs).containsAll(listOf("usb","card")))
        val selected=File(mounts.roots.getValue("card/"+active),"note")
        selected.writeText("new work")
        mounts.offline=null
        repeat(2) { storage().recover() }
        assertEquals(setOf("card/"+active),mounts.roots.keys)
        assertFalse("usb" in storageGrants(prefs))
        assertEquals("new work",selected.readText())
    }

    private fun Registry.installCutefish(mounts:Mounts,onStage:(Installed)->Unit={}) {
        install(cutefishBase,Mode.CHROOT,bulk="usb",initialize={ stage,item ->
            onStage(item)
            HomeStorage(stage,storagePreferences(app,item),mounts) { _,_ -> error("no snapshots") }.move("usb")
        }) { stage ->
            check(File(stage,"rootfs").mkdir())
            1L to cutefishBase.sha
        }
    }

    @Test fun firstLaunchAfterDisconnectAtSetupExitReopensTheSameEmptyHome() {
        val registry=Registry(temp.newFolder())
        val mounts=Mounts()
        registry.installCutefish(mounts)
        val item=registry.list().single()
        val original=checkNotNull(storagePreferences(app,item).liveRef())
        assertTrue(mounts.volume.list()!!.isEmpty())
        assertEquals(2,mounts.opens) // creation and independent readback
        val mode=runtimeFor(item,Task.SETUP,null)
        assertNull(MountedHomes.reserve(app,item,Task.SETUP,mode))
        prepareHome(File(item.folder,"rootfs"))
        assertEquals(HomeRelease.NONE,MountedHomes.finish(item))

        // Unplug with the completed setup log still on screen. No Done action.
        val key=mounts.roots.keys.single()
        val drive=checkNotNull(mounts.roots.remove(key))
        val restored=registry.list().single()
        assertFalse(homeSelection(app,restored).needsSave)
        mounts.roots[key]=Files.move(drive.toPath(),temp.root.toPath().resolve("remounted")).toFile()
        val prefs=storagePreferences(app,restored)
        HomeStorage(restored.folder,prefs,mounts) { _,_ -> error("no snapshots") }.start()
        val ref=checkNotNull(prefs.liveRef())
        assertEquals(original.id,ref.id)
        assertArrayEquals(original.key,ref.key)
        mounts.mounted(homeSelection(app,restored).token,ref,false) { root ->
            Files.write(root.resolve("first"),byteArrayOf(42))
        }
        assertArrayEquals(byteArrayOf(42),File(mounts.volume,"first").readBytes())
        assertTrue(File(restored.folder,"rootfs/home/luminux").list()!!.isEmpty())
    }

    @Test fun providerCloseFailureDuringCreationOrReadbackPreventsPublication() {
        for(attempt in 1..2) {
            val mounts=Mounts().apply { failOnClose=attempt }
            val registry=Registry(temp.newFolder())
            lateinit var staged:Installed
            assertThrows(IllegalStateException::class.java) { registry.installCutefish(mounts) { staged=it } }
            assertEquals(attempt,mounts.opens)
            assertTrue(registry.list().isEmpty())
            assertTrue(mounts.roots.isEmpty())
            assertNull(storagePreferences(app,staged).liveRef())
            assertEquals("",homeSelection(app,staged).token)
        }
    }

    @Test fun mountedHomeRemainsOnTheDriveBetweenSessionsAndMovesBothWays() {
        val item=installation(Mode.CHROOT)
        val prefs=storagePreferences(app,item)
        val mounts=Mounts()
        val home=File(item.folder,"rootfs/home/luminux")
        val path=".config/luminux/app"
        File(home,path).apply { parentFile!!.mkdirs();writeText("first") }
        Files.createSymbolicLink(File(home,"link").toPath(),File("/").toPath())
        val storage=HomeStorage(item.folder,prefs,mounts) { _,_ -> error("no snapshots") }
        storage.move("usb")
        assertTrue(homeSelection(app,item).live)
        assertFalse(homeSelection(app,item).needsSave)
        assertFalse(home.exists())
        assertEquals("first",File(mounts.volume,path).readText())
        File(mounts.volume,path).writeText("edited on removable drive")
        repeat(3) {
            storage.start { fail("no copy on startup") }
            assertTrue(home.list()!!.isEmpty())
        }
        assertEquals(2,mounts.opens)
        val hidden=File(home,"keep").apply { writeText("local") }
        assertThrows(IllegalStateException::class.java) { storage.start() }
        assertEquals("local",hidden.readText())
        hidden.delete()
        storage.move("sd")
        assertTrue(home.list()!!.isEmpty())
        assertEquals("edited on removable drive",File(mounts.volume,path).readText())
        storage.move("")
        assertEquals("",homeSelection(app,item).token)
        assertTrue(mounts.roots.isEmpty())
        assertEquals("edited on removable drive",File(home,path).readText())
        assertEquals("/",Files.readSymbolicLink(File(home,"link").toPath()).toString())
    }

    @Test fun failedReadbackAndInterruptedDetachKeepOriginalHome() {
        val item=installation(Mode.CHROOT)
        val prefs=storagePreferences(app,item)
        val mounts=Mounts()
        val home=File(item.folder,"rootfs/home/luminux")
        val doc=File(home,"doc").apply { writeText("original") }
        val storage=HomeStorage(item.folder,prefs,mounts) { _,_ -> error("no snapshots") }
        mounts.corrupt=true
        assertThrows(IllegalStateException::class.java) { storage.move("usb") }
        assertEquals("original",doc.readText())
        assertTrue(mounts.roots.isEmpty())
        Files.move(home.toPath(),File(item.folder,".home-source-"+LiveRef().id).toPath())
        storage.start()
        assertEquals("original",doc.readText())
        mounts.corrupt=false
        storage.move("usb")
        val id=prefs.liveRef()!!.id
        val stage=File(item.folder,".home-return-$id")
        stage.mkdir()
        File(stage,"doc").writeText("incomplete")
        storage.start()
        assertFalse(stage.exists())
        assertFalse(doc.exists())
        // Killed just after the switch back to internal storage.
        stage.mkdir()
        File(stage,"doc").writeText("verified")
        prefs.edit().clear().commit()
        storage.start()
        assertEquals("verified",doc.readText())
    }

    @Test fun upgradesTheOldArchiveDirectlyToTheNewMount() {
        val item=installation(Mode.CHROOT)
        val drive=Drive(temp.newFolder())
        val prefs=storagePreferences(app,item)
        val mounts=Mounts()
        val doc=File(item.folder,"rootfs/home/luminux/.profile").apply { writeText("legacy") }
        HomeStorage(item.folder,prefs) { _,_ -> drive }.move("usb")
        assertTrue(homeSelection(app,item).legacy)
        val storage=HomeStorage(item.folder,prefs,mounts) { _,_ -> drive }
        storage.start {
            assertFalse(doc.exists())
            assertFalse(item.folder.list()!!.any { it.startsWith(".home-load-") })
        }
        assertTrue(homeSelection(app,item).live)
        assertEquals("legacy",File(mounts.volume,".profile").readText())
        assertTrue(drive.folder.list()!!.isEmpty())
        assertFalse(doc.exists())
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
