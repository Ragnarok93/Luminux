// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.ContentResolver
import android.content.Intent
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract as Docs
import android.provider.DocumentsContract.Document
import android.provider.OpenableColumns
import android.system.Os
import android.system.OsConstants.*
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.WRITE
import java.util.UUID

internal class TransferError(val explanation:String):IOException(explanation)

internal fun bulkLabel(token:String):String {
    if(token.isEmpty()) return "Internal · ~/Bulk"
    return runCatching {
        val id=Docs.getTreeDocumentId(Uri.parse(token))
        val device=id.substringBefore(':',"").let { if(it=="primary") "Device" else it }
        listOf(device,id.substringAfter(':')).filter { it.isNotBlank() }.joinToString(" · ")
            .filter { it >= ' ' }.take(140)
    }.getOrNull()?.takeIf(String::isNotBlank) ?: "Selected folder"
}

internal fun bulkChild(item:Installed):String {
    val id=item.folder.name.removePrefix("linux-")
    require(id.matches(Regex("[A-Za-z0-9_-]{1,80}")))
    return "Luminux-$id"
}

private const val LOST_FOLDER="Bulk storage is unavailable. Reconnect it and retry, or choose a folder again."
private const val DUPLICATE="That filename already exists. Rename the source or choose another destination."
private const val FORMAT="Choose storage that allows new folders, files and renaming."
private const val MIME="application/octet-stream"

private fun ContentResolver.writableTree(uri:Uri):Uri {
    require(uri.scheme==ContentResolver.SCHEME_CONTENT && Docs.isTreeUri(uri))
    if(persistedUriPermissions.none { it.uri==uri && it.isReadPermission && it.isWritePermission })
        throw TransferError(LOST_FOLDER)
    val root=Docs.buildDocumentUriUsingTree(uri,Docs.getTreeDocumentId(uri))
    query(root,arrayOf(Document.COLUMN_MIME_TYPE,Document.COLUMN_FLAGS),null,null,null)?.use {
        if(!it.moveToFirst()) throw TransferError(LOST_FOLDER)
        if(it.getString(0)!=Document.MIME_TYPE_DIR || it.getInt(1) and Document.FLAG_DIR_SUPPORTS_CREATE==0)
            throw TransferError(FORMAT)
    } ?: throw TransferError(LOST_FOLDER)
    return root
}

@Composable
internal fun BulkPicker(selection:String,onChange:(String)->Unit) {
    val resolver=LocalContext.current.contentResolver
    val scope=rememberCoroutineScope()
    var error by remember(selection) { mutableStateOf<String?>(null) }
    var checking by remember { mutableStateOf(false) }
    val resumed=(LocalActivity.current as? MainActivity)?.resumed ?: true
    LaunchedEffect(resumed,selection) {
        if(resumed && selection.isNotEmpty()) {
            val valid=withContext(Dispatchers.IO) { runCatching { resolver.writableTree(Uri.parse(selection)) }.isSuccess }
            error=if(valid) null else LOST_FOLDER
        }
    }
    val picker=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { tree ->
        if(tree!=null) scope.launch {
            checking=true
            try {
                withContext(Dispatchers.IO) {
                    val flags=Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                    resolver.takePersistableUriPermission(tree,flags)
                    resolver.writableTree(tree)
                }
                error=null
                onChange(tree.toString())
            } catch(e:CancellationException) { throw e }
            catch(_:Exception) { error="Couldn’t keep read and write access. Pick a writable folder on this device, SD card or USB drive." }
            finally { checking=false }
        }
    }
    Text("Bulk storage",style=MaterialTheme.typography.titleMedium)
    Text(bulkLabel(selection),color=colors.primary,style=MaterialTheme.typography.bodyLarge)
    Text("Use Clipboard and files to save large files here. Each system gets its own folder. Linux and its cache stay internal. Changing folders leaves existing files in place.",
        color=colors.onSurfaceVariant,style=MaterialTheme.typography.bodyMedium)
    if(checking) LinearProgressIndicator(Modifier.fillMaxWidth())
    error?.let { Text(it,color=colors.error) }
    OutlinedButton({
        runCatching { picker.launch(null) }.onFailure { error="No Android folder picker is available." }
    },enabled=!checking,modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) {
        Text(if(selection.isEmpty()) "Choose folder on device, SD or USB" else "Change folder")
    }
    if(selection.isNotEmpty()) TextButton({ onChange("") },enabled=!checking) { Text("Use internal storage") }
}

// Stream real file bytes without materializing another full copy in /tmp.
internal fun copyBulk(source:InputStream,out:OutputStream,expected:Long?,
                      writable:()->Long={Long.MAX_VALUE},tick:(Long)->Unit={}):Long {
    val buffer=ByteArray(256*1024)
    var total=0L
    var remaining=writable()
    if(expected!=null && expected>remaining) throw TransferError("Free space on the destination and try again.")
    var checkpoint=0L
    while(true) {
        val n=source.read(buffer)
        if(n<0) break
        if(total>=checkpoint) {
            tick(total)
            remaining=writable()
            checkpoint=total+8*MIB
        }
        if(n>remaining) throw TransferError("Free space on the destination and try again.")
        out.write(buffer,0,n)
        total+=n
        remaining-=n
    }
    if(expected!=null && total!=expected) throw TransferError("File size changed during the transfer. Retry when the file is ready.")
    tick(total)
    return total
}

internal fun validBulkName(name:String)=name.isNotBlank() && name==name.trim() &&
    !name.startsWith('.') && name.toByteArray().size<=180 &&
    name.none { it.isISOControl() || it in "/\\:*?\"<>|" }

private fun descriptor(path:File):ParcelFileDescriptor {
    val fd=Os.open(path.path,O_RDONLY or O_NOFOLLOW or O_NONBLOCK or closeOnExecFlag,0)
    try { return ParcelFileDescriptor.dup(fd) } finally { Os.close(fd) }
}

// Keep the parent pinned throughout each operation. Leaf names never come from
// a guest command line. Reject symbolic links, devices, FIFOs and hard links.
private fun <T> guestFolder(item:Installed,leaf:String,block:(File)->T):T {
    fun open(path:File,index:Int):T {
        val parts=arrayOf("rootfs","home","luminux",leaf)
        if(index==parts.size) path.mkdir()
        return descriptor(path).use {
            check(S_ISDIR(Os.fstat(it.fileDescriptor).st_mode))
            val dir=File("/proc/self/fd/"+it.fd)
            if(index==parts.size) block(dir) else open(File(dir,parts[index]),index+1)
        }
    }
    return open(item.folder,0)
}

internal fun newBulkFile(folder:File,name:String,write:(OutputStream)->Unit) {
    require(validBulkName(name))
    val file=File(folder,name).toPath()
    if(Files.exists(file,NOFOLLOW_LINKS)) throw TransferError(DUPLICATE)
    val out=Files.newOutputStream(file,CREATE_NEW,WRITE)
    try { out.use(write) }
    catch(t:Throwable) {
        runCatching { Files.deleteIfExists(file) }
        throw t
    }
}

private data class Doc(val uri:Uri,val name:String,val type:String,val bytes:Long?)

private class ExternalBulk(private val resolver:ContentResolver,token:String,item:Installed) {
    private val tree=Uri.parse(token)
    private val child=bulkChild(item)

    private fun children(folder:Uri,match:String?=null):List<Doc> {
        val list=Docs.buildChildDocumentsUriUsingTree(tree,Docs.getDocumentId(folder))
        val columns=arrayOf(Document.COLUMN_DOCUMENT_ID,Document.COLUMN_DISPLAY_NAME,Document.COLUMN_MIME_TYPE,Document.COLUMN_SIZE)
        val result=mutableListOf<Doc>()
        resolver.query(list,columns,null,null,null)?.use { cursor ->
            while(cursor.moveToNext()) {
                val name=cursor.getString(1) ?: continue
                if(match!=null && name!=match) continue
                if(!validBulkName(name)) continue
                val type=cursor.getString(2) ?: continue
                if(match==null && type==Document.MIME_TYPE_DIR) continue
                val bytes=if(cursor.isNull(3)) null else cursor.getLong(3).takeIf { it>=0 }
                result.add(Doc(Docs.buildDocumentUriUsingTree(tree,cursor.getString(0)),name,type,bytes))
                if(match!=null || result.size>=256) break
            }
        } ?: throw TransferError(LOST_FOLDER)
        return result
    }

    private fun directory():Uri {
        val parent=resolver.writableTree(tree)
        val found=children(parent,child).firstOrNull()
        if(found!=null) {
            if(found.type!=Document.MIME_TYPE_DIR) throw TransferError(DUPLICATE)
            return found.uri
        }
        return Docs.createDocument(resolver,parent,Document.MIME_TYPE_DIR,child) ?: throw TransferError(FORMAT)
    }

    fun list()=children(directory()).map { it.name }.sorted()
    fun read(name:String,consume:(InputStream,Long?)->Unit) {
        val doc=children(directory(),name).firstOrNull() ?: throw TransferError(LOST_FOLDER)
        check(doc.type!=Document.MIME_TYPE_DIR)
        checkNotNull(resolver.openInputStream(doc.uri)).use { consume(it,doc.bytes) }
    }

    fun write(name:String,write:(OutputStream)->Long) {
        val folder=directory()
        if(children(folder,name).isNotEmpty()) throw TransferError(DUPLICATE)
        val target=Docs.createDocument(resolver,folder,MIME,"Luminux-"+UUID.randomUUID()+".partial")
            ?: throw TransferError(FORMAT)
        var committed=false
        try {
            val copied=checkNotNull(resolver.openOutputStream(target,"w")).use(write)
            resolver.query(target,arrayOf(Document.COLUMN_SIZE),null,null,null)?.use {
                check(it.moveToFirst() && (it.isNull(0) || it.getLong(0)==copied))
            } ?: throw TransferError(LOST_FOLDER)
            if(children(folder,name).isNotEmpty()) throw TransferError(DUPLICATE)
            Docs.renameDocument(resolver,target,name) ?: throw TransferError(FORMAT)
            committed=true
        } finally {
            if(!committed) runCatching { Docs.deleteDocument(resolver,target) }
        }
    }
}

internal class BulkFiles(private val item:Installed,private val resolver:ContentResolver,private val token:String) {
    private fun <T> access(action:(ExternalBulk)->T):T {
        try { return action(ExternalBulk(resolver,token,item)) }
        catch(e:CancellationException) { throw e }
        catch(e:TransferError) { throw e }
        catch(_:Exception) { throw TransferError(LOST_FOLDER) }
    }

    fun list(linux:Boolean=false):List<String> {
        if(!linux && token.isNotEmpty()) return access { it.list() }
        return guestFolder(item,if(linux) "Android" else "Bulk") { dir ->
            Files.newDirectoryStream(dir.toPath()).use { entries ->
                entries.asSequence().filter { Files.isRegularFile(it,NOFOLLOW_LINKS) }
                    .map { it.fileName.toString() }.filter(::validBulkName).take(256).sorted().toList()
            }
        }
    }

    private fun guestInput(folder:String,name:String,consume:(InputStream,Long?)->Unit) =
        guestFolder(item,folder) { dir ->
            descriptor(File(dir,name)).use { opened ->
                val st=Os.fstat(opened.fileDescriptor)
                check(S_ISREG(st.st_mode) && st.st_nlink==1L)
                ParcelFileDescriptor.AutoCloseInputStream(opened).use { consume(it,st.st_size) }
            }
        }

    private fun saveLinux(folder:String,name:String,input:InputStream,bytes:Long?,tick:(Long)->Unit) =
        guestFolder(item,folder) { dir ->
            newBulkFile(dir,name) { out ->
                copyBulk(input,out,bytes,{ item.folder.usableSpace-CACHE_RESERVE_BYTES },tick)
            }
        }

    fun save(name:String,input:InputStream,bytes:Long?,tick:(Long)->Unit) {
        require(validBulkName(name))
        if(token.isEmpty()) saveLinux("Bulk",name,input,bytes,tick)
        else access { it.write(name) { out -> copyBulk(input,out,bytes,tick=tick) } }
    }

    fun fromLinux(name:String,tick:(Long)->Unit) {
        require(validBulkName(name))
        guestInput("Android",name) { input,bytes -> save(name,input,bytes,tick) }
    }

    fun toLinux(name:String,tick:(Long)->Unit) {
        require(validBulkName(name))
        val consume={ input:InputStream,bytes:Long? -> saveLinux("Android",name,input,bytes,tick) }
        if(token.isEmpty()) guestInput("Bulk",name,consume)
        else access { it.read(name,consume) }
    }
}

@Composable
internal fun BulkDialog(item:Installed,onClose:()->Unit) {
    val resolver=LocalContext.current.contentResolver
    val token=rememberBulkSelection(item)
    val store=remember(token,item.folder) { BulkFiles(item,resolver,token) }
    val scope=rememberCoroutineScope()
    var linux by remember(store) { mutableStateOf(false) }
    var files by remember(store) { mutableStateOf(emptyList<String>()) }
    var status by remember(store) { mutableStateOf("") }
    var busy by remember(store) { mutableStateOf(false) }
    var copied by remember(store) { mutableLongStateOf(0L) }
    fun transfer(operation:((Long)->Unit)->String) {
        if(busy) return
        busy=true
        copied=0L
        status=""
        scope.launch {
            try {
                status=withContext(Dispatchers.IO) {
                    val task=currentCoroutineContext()
                    operation { count ->
                        task.ensureActive()
                        copied=count
                    }
                }
            } catch(e:CancellationException) { throw e }
            catch(e:TransferError) { status=e.explanation }
            catch(_:Exception) { status="Couldn’t copy the file. Check storage, permissions and free space, then retry." }
            finally { busy=false }
        }
    }
    fun browse(sourceLinux:Boolean) {
        files=emptyList()
        linux=sourceLinux
        transfer {
            val names=store.list(sourceLinux)
            files=names
            when {
                names.isEmpty() -> "This folder has no supported files."
                sourceLinux -> "Choose a file to copy to bulk storage."
                else -> "Choose a file to copy to ~/Android."
            }
        }
    }
    val importFile=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if(uri!=null) {
            files=emptyList()
            transfer { tick ->
                require(uri.scheme==ContentResolver.SCHEME_CONTENT)
                var name="Document"
                var bytes:Long?=null
                resolver.query(uri,arrayOf(OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE),null,null,null)?.use {
                    if(it.moveToFirst()) {
                        name=it.getString(0)?.let { title -> if(validBulkName(title)) title else transferName(title) } ?: name
                        if(!it.isNull(1)) bytes=it.getLong(1).takeIf { size -> size>=0 }
                    }
                }
                checkNotNull(resolver.openInputStream(uri)).use { store.save(name,it,bytes,tick) }
                "Saved $name to bulk storage."
            }
        }
    }
    AlertDialog(
        onDismissRequest={ if(!busy) onClose() },
        title={ Text("Bulk files") },
        text={
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                verticalArrangement=Arrangement.spacedBy(8.dp)) {
                Text(bulkLabel(token),style=MaterialTheme.typography.titleMedium)
                if(token.isNotEmpty()) Text(bulkChild(item),style=MaterialTheme.typography.bodySmall)
                Text("Place files in ~/Android to save them here. Copies leave the original in place. Existing files are kept.",
                    style=MaterialTheme.typography.bodyMedium)
                val button=Modifier.fillMaxWidth().heightIn(min=48.dp)
                FilledTonalButton({ browse(true) },enabled=!busy,modifier=button) { Text("Save from Linux") }
                OutlinedButton({ importFile.launch(arrayOf("*/*")) },enabled=!busy,modifier=button) { Text("Save from Android") }
                OutlinedButton({ browse(false) },enabled=!busy,modifier=button) { Text("Copy back to Linux") }
                if(!busy) InstanceStorage(item)
                if(busy) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                    Text(if(copied>0) "Copied ${copied/MIB} MiB" else "Working…")
                }
                if(status.isNotBlank()) Text(status,style=MaterialTheme.typography.bodyMedium)
                for(name in files) {
                    TextButton({
                        transfer { tick ->
                            if(linux) store.fromLinux(name,tick) else store.toLinux(name,tick)
                            if(linux) "Saved $name to bulk storage." else "Saved to ~/Android/$name"
                        }
                    },enabled=!busy,modifier=button) { Text(name) }
                }
            }
        },
        confirmButton={ TextButton(onClose,enabled=!busy) { Text("Done") } }
    )
}
