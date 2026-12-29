// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Intent
import android.database.MatrixCursor
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import org.robolectric.shadows.ShadowContentResolver
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.nio.file.Files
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
class BulkStorageTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun disconnectedVolumeDoesNotRedirectOrForgetTheSelection() {
        val app=RuntimeEnvironment.getApplication()
        val item=Installed(temp.newFolder("linux-one"),"Test",Mode.CHROOT,0,"custom")
        val second=item.copy(folder=temp.newFolder("linux-two"),mode=Mode.PROOT)
        val uri=DocumentsContract.buildTreeDocumentUri("com.android.externalstorage.documents","ABCD-EF01:Documents/Linux")
        setBulk(app,item,uri.toString())
        assertEquals("ABCD-EF01 · Documents/Linux",bulkLabel(selectedBulk(app,item)))
        assertEquals("Internal · ~/Bulk",bulkLabel(selectedBulk(app,second)))
        assertNotEquals(bulkChild(item),bulkChild(second))
        val files=BulkFiles(item,app.contentResolver,selectedBulk(app,item))
        val failure=assertThrows(TransferError::class.java) {
            files.save("file.bin",byteArrayOf(1).inputStream(),1L) {}
        }
        assertTrue(failure.explanation.contains("Reconnect"))
        assertTrue(item.folder.listFiles().orEmpty().isEmpty())
        assertEquals(uri.toString(),selectedBulk(app,item))
        assertThrows(TransferError::class.java) { files.list() }
        setBulk(app,item,"")
        assertEquals("",selectedBulk(app,item))
    }

    @Test fun savedVolumeCanGoOfflineAndReturnWithoutASelectionChange() {
        val resolver=RuntimeEnvironment.getApplication().contentResolver
        val authority="test.luminux.bulk"
        val tree=DocumentsContract.buildTreeDocumentUri(authority,"usb")
        val item=Installed(temp.newFolder("linux-reconnect"),"Test",Mode.PROOT,0,"custom")
        var online=true
        val provider=object:ContentProvider() {
            override fun onCreate()=true
            override fun insert(uri:Uri,values:ContentValues?):Uri?=null
            override fun getType(uri:Uri):String?=null
            override fun update(uri:Uri,values:ContentValues?,selection:String?,selectionArgs:Array<out String>?)=0
            override fun delete(uri:Uri,selection:String?,selectionArgs:Array<out String>?)=0
            override fun query(uri:Uri,projection:Array<out String>?,selection:String?,
                               selectionArgs:Array<out String>?,sortOrder:String?):MatrixCursor {
                if(!online) throw IOException("Disconnected")
                val cursor=MatrixCursor(checkNotNull(projection))
                when {
                    uri.lastPathSegment!="children" ->
                        cursor.addRow(arrayOf<Any>(Document.MIME_TYPE_DIR,Document.FLAG_DIR_SUPPORTS_CREATE))
                    DocumentsContract.getDocumentId(uri)=="usb" ->
                        cursor.addRow(arrayOf<Any>("system",bulkChild(item),Document.MIME_TYPE_DIR,0L))
                    else -> cursor.addRow(arrayOf<Any>("id","clip.mp4","video/mp4",1024L))
                }
                return cursor
            }
        }
        ShadowContentResolver.registerProviderInternal(authority,provider)
        resolver.takePersistableUriPermission(tree,Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        val volume=BulkFiles(item,resolver,tree.toString())
        assertEquals(listOf("clip.mp4"),volume.list())
        online=false
        assertThrows(TransferError::class.java) { volume.list() }
        online=true
        assertEquals(listOf("clip.mp4"),volume.list())
    }

    @Test fun interruptedWritePreservesSourceAndCanBeRetried() {
        val folder=temp.newFolder()
        val source=temp.newFile().apply { writeText("saved document") }
        val target=File(folder,"archive.zip")
        assertThrows(IOException::class.java) {
            newBulkFile(folder,target.name) { output ->
                source.inputStream().use { copyBulk(it,output,source.length()+1) }
            }
        }
        assertFalse(target.exists())
        assertEquals("saved document",source.readText())
        newBulkFile(folder,target.name) { output ->
            source.inputStream().use { copyBulk(it,output,source.length()) }
        }
        assertEquals(source.readText(),target.readText())
        assertThrows(TransferError::class.java) { newBulkFile(folder,target.name) { it.write(1) } }
        assertEquals("saved document",target.readText())
        Files.createSymbolicLink(File(folder,"link").toPath(),source.toPath())
        assertThrows(TransferError::class.java) { newBulkFile(folder,"link") { it.write(2) } }
        assertEquals("saved document",source.readText())
    }

    @Test fun publicationIsExclusiveAndNeverCleansUpAGuestReplacement() {
        val privateDir=temp.newFolder()
        val guest=temp.newFolder()
        val dest=File(guest,"report.pdf")
        assertThrows(TransferError::class.java) {
            newBulkFile(guest,dest.name,privateDir) {
                it.write("in progress".toByteArray())
                assertFalse(dest.exists())
                dest.writeText("created in Linux")
            }
        }
        assertEquals("created in Linux",dest.readText())
        assertTrue(privateDir.listFiles()!!.isEmpty())
        val other=File(guest,"other.pdf")
        assertThrows(IOException::class.java) {
            newBulkFile(guest,other.name,privateDir) {
                other.writeText("still here")
                throw IOException("cancelled")
            }
        }
        assertEquals("still here",other.readText())
        assertTrue(privateDir.listFiles()!!.isEmpty())
    }

    @Test fun cleanupOnlyTouchesReservedPrivateStagingFiles() {
        val item=Installed(temp.newFolder("linux-private"),"Test",Mode.PROOT,0,"local")
        val name=".luminux-bulk-"+java.util.UUID.randomUUID()+".partial"
        val partial=File(item.folder,name).apply { writeText("unfinished") }
        val other=File(item.folder,"backup.partial").apply { writeText("keep") }
        val guest=File(item.folder,"rootfs").apply { mkdir() }
        val personal=File(guest,name).apply { writeText("guest") }
        val link=File(item.folder,".luminux-bulk-"+java.util.UUID.randomUUID()+".partial")
        Files.createSymbolicLink(link.toPath(),other.toPath())
        cleanBulkStage(item)
        assertFalse(partial.exists())
        assertTrue(Files.isSymbolicLink(link.toPath()))
        assertEquals("keep",other.readText())
        assertEquals("guest",personal.readText())
    }

    @Test fun pagingCanReachBeyondTheOldLimitWithoutListingPendingDocuments() {
        val files=(1..315).map { "file-$it.txt" }
        val entries=(listOf("Luminux-"+java.util.UUID.randomUUID()+".partial",".hidden")+files).asSequence()
        val names=mutableListOf<String>()
        do {
            val page=bulkPage(entries,names.size)
            assertTrue(page.names.size in 1..BULK_PAGE_SIZE)
            names+=page.names
        } while(page.more)
        assertEquals(files.sorted(),names.sorted())
        assertFalse(bulkPage(entries,files.size).more)
        assertEquals(listOf("mine.partial"),bulkPage(sequenceOf("mine.partial"),0).names)
    }

    @Test fun grantCleanupProtectsOtherFeaturesAndSharedOrRecentlyChosenTrees() {
        val app=RuntimeEnvironment.getApplication()
        val resolver=app.contentResolver
        val flags=Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        fun grant(id:String)=DocumentsContract.buildTreeDocumentUri("test.bulk",id).also {
            resolver.takePersistableUriPermission(it,flags)
        }
        val shared=grant("shared")
        val other=grant("other")
        val renewed=grant("renewed")
        val stale=grant("stale")
        val prefs=app.getSharedPreferences("luminux-bulk-grants-v1",android.content.Context.MODE_PRIVATE)
        val times=resolver.persistedUriPermissions.associate { it.uri to it.persistedTime }
        for(uri in listOf(shared,renewed,stale)) {
            val time=times.getValue(uri)
            prefs.edit().putLong(uri.toString(),if(uri==renewed) time-1 else time).apply()
        }
        val active=setOf(shared.toString())
        fun held(uri:Uri)=resolver.persistedUriPermissions.any { it.uri==uri }
        releaseUnusedBulkTrees(app,active,times.getValue(stale)+1000L)
        assertTrue(held(stale))
        releaseUnusedBulkTrees(app,active,times.getValue(stale)+172_800_000L)
        assertFalse(held(stale))
        assertTrue(held(other))
        assertTrue(held(shared))
        assertTrue(held(renewed))
    }

    @Test fun lowSpaceAndUnsafeNamesFailBeforeWriting() {
        for(name in listOf("","../escape","../","/etc/hosts","one\\two","bad\nname",".hidden","x".repeat(200)))
            assertFalse(name,validBulkName(name))
        assertTrue(validBulkName("résumé 1.pdf"))
        val bytes=ByteArrayOutputStream()
        assertThrows(TransferError::class.java) {
            copyBulk(byteArrayOf(1,2).inputStream(),bytes,2L,{1})
        }
        assertEquals(0,bytes.size())
    }

    @Test fun largeTransfersAreStreamedWithLongCounters() {
        val count=3L*1024*MIB
        var remaining=count
        val input=object:InputStream() {
            override fun read():Int=error("Unbuffered read")
            override fun read(data:ByteArray,off:Int,len:Int):Int {
                if(remaining==0L) return -1
                val n=minOf(remaining,len.toLong()).toInt()
                remaining-=n
                return n
            }
        }
        var copied=0L
        val output=object:OutputStream() {
            override fun write(b:Int)=error("Unbuffered write")
            override fun write(data:ByteArray,off:Int,len:Int) { copied+=len }
        }
        assertEquals(count,copyBulk(input,output,count))
        assertEquals(count,copied)
        assertEquals(0L,remaining)
    }
}
