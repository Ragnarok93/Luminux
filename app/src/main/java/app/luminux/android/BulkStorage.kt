// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.ContentResolver
import android.content.Context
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
import java.nio.file.FileAlreadyExistsException
import java.nio.file.Path
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.WRITE
import java.util.UUID

internal class TransferError(val explanation:String):IOException(explanation)

internal fun bulkLabel(token:String):String {
    if(token.isEmpty()) return "Internal storage"
    if(isPortable(token)) return "Removable storage · "+token.removePrefix("portable:")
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

private const val LOST_FOLDER="Storage unavailable. Reconnect the drive or grant folder access again."
private const val DUPLICATE="That filename already exists. Rename the source or choose another destination."
private const val FORMAT="Choose storage that allows new folders, files and renaming."
private const val MIME="application/octet-stream"

private fun ContentResolver.writableTree(uri:Uri,requirePersisted:Boolean=true,
                                         signal:android.os.CancellationSignal?=null):Uri {
    require(uri.scheme==ContentResolver.SCHEME_CONTENT && Docs.isTreeUri(uri))
    if(requirePersisted && persistedUriPermissions.none { it.uri==uri && it.isReadPermission && it.isWritePermission })
        throw TransferError(LOST_FOLDER)
    val root=Docs.buildDocumentUriUsingTree(uri,Docs.getTreeDocumentId(uri))
    query(root,arrayOf(Document.COLUMN_MIME_TYPE,Document.COLUMN_FLAGS),null,null,null,signal)?.use {
        if(!it.moveToFirst()) throw TransferError(LOST_FOLDER)
        if(it.getString(0)!=Document.MIME_TYPE_DIR || it.getInt(1) and Document.FLAG_DIR_SUPPORTS_CREATE==0)
            throw TransferError(FORMAT)
    } ?: throw TransferError(LOST_FOLDER)
    return root
}

private const val TREE_FLAGS=Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
private val bulkLock=Any()
private val currentChoices=mutableSetOf<String>()
private var bulkRecovered=false
private fun ownedTrees(app:Context)=app.getSharedPreferences("luminux-bulk-grants-v1",Context.MODE_PRIVATE)

// The temporary picker grant is enough for validation. Never claim ownership
// of permissions which another feature had already acquired.
internal fun acquireBulkTree(app:Context,tree:Uri) {
    val resolver=app.contentResolver
    resolver.writableTree(tree,requirePersisted=false)
    synchronized(bulkLock) {
        val previous=resolver.persistedUriPermissions.firstOrNull { it.uri==tree }
        if(previous==null || !previous.isReadPermission || !previous.isWritePermission)
            resolver.takePersistableUriPermission(tree,TREE_FLAGS)
        val saved=resolver.persistedUriPermissions.firstOrNull {
            it.uri==tree && it.isReadPermission && it.isWritePermission
        } ?: throw TransferError(LOST_FOLDER)
        val token=tree.toString()
        currentChoices.add(token)
        if(previous==null && saved.persistedTime>0) {
            ownedTrees(app).edit().putLong(token,saved.persistedTime).apply()
        }
    }
}

private val privateStage=Regex("[.]luminux-bulk-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}[.]partial")

internal fun cleanBulkStage(item:Installed) {
    item.folder.listFiles().orEmpty().filter {
        privateStage.matches(it.name) && Files.isRegularFile(it.toPath(),NOFOLLOW_LINKS)
    }.forEach { Files.deleteIfExists(it.toPath()) }
}

// Recover once after the full registry is loaded. Never query a drive to
// decide whether it is still selected. Disconnected drives retain access.
// Give abandoned setup choices a day for Android to restore an in-flight form.
internal fun recoverBulk(app:Context,items:List<Installed>) = synchronized(bulkLock) {
    if(bulkRecovered) return@synchronized
    bulkRecovered=true
    items.forEach { runCatching { cleanBulkStage(it) } }
    val active=items.mapTo(mutableSetOf()) { selectedBulk(app,it) }
    items.forEach { active.addAll(storageGrants(storagePreferences(app,it))) }
    active.addAll(currentChoices)
    releaseUnusedBulkTrees(app,active,System.currentTimeMillis())
}

internal fun releaseUnusedBulkTrees(app:Context,active:Set<String>,now:Long) {
    val resolver=app.contentResolver
    val prefs=ownedTrees(app)
    val grants=resolver.persistedUriPermissions.associateBy { it.uri.toString() }
    for((token,whenSaved) in prefs.all) {
        if(whenSaved !is Long || token in active || whenSaved<=0 || now-whenSaved<86_400_000L) continue
        val grant=grants[token]
        if(grant!=null && grant.persistedTime==whenSaved && grant.isReadPermission &&
            grant.isWritePermission && Docs.isTreeUri(grant.uri)) {
            // A permission renewed elsewhere no longer belongs to this feature.
            try { resolver.releasePersistableUriPermission(grant.uri,TREE_FLAGS) }
            catch(_:Exception) { continue }
        }
        prefs.edit().remove(token).apply()
    }
}

private class LocalHomePicker:ActivityResultContracts.OpenDocumentTree() {
    override fun createIntent(context:Context,input:Uri?)=
        super.createIntent(context,input).putExtra(Intent.EXTRA_LOCAL_ONLY,true)
}

@Composable
internal fun BulkPicker(selection:String,checking:Boolean,onChecking:(Boolean)->Unit,mode:Mode,onChange:suspend (String)->Unit) {
    val app=LocalContext.current.applicationContext
    val resolver=app.contentResolver
    val scope=rememberCoroutineScope()
    var error by remember(selection) { mutableStateOf<String?>(null) }
    var unavailable by remember(selection) { mutableStateOf(false) }
    val resumed=(LocalActivity.current as? MainActivity)?.resumed ?: true
    var drives by remember { mutableStateOf(emptyMap<String,String>()) }
    LaunchedEffect(resumed,selection,mode) {
        if(resumed && mode==Mode.PROOT) drives=withContext(Dispatchers.IO) { portableChoices(app) }
        if(resumed && selection.isNotEmpty() && !isPortable(selection)) {
            val valid=withContext(Dispatchers.IO) { runCatching { resolver.writableTree(Uri.parse(selection)) }.isSuccess }
            unavailable=!valid
        }
    }
    fun choose(tree:Uri?) {
        if(checking) return
        onChecking(true)
        error=null
        scope.launch {
            try {
                if(tree!=null) {
                    if(mode==Mode.PROOT && tree.toString()!=selection) {
                        error=LEGACY_PORTABLE
                        return@launch
                    }
                    try { withContext(Dispatchers.IO) { acquireBulkTree(app,tree) } }
                    catch(e:CancellationException) { throw e }
                    catch(_:Exception) {
                        error="Couldn’t keep read and write access. Pick a writable folder on this device, SD card or USB drive."
                        return@launch
                    }
                }
                onChange(tree?.toString().orEmpty())
                unavailable=false
            } catch(e:CancellationException) { throw e }
            catch(e:IllegalStateException) {
                error=e.message?.takeIf { it==HOME_LOST || it==HOME_SAVE_FAILED }
                    ?: "Wait for the current Home operation to finish and retry."
            }
            catch(_:Exception) { error="Couldn’t save the storage location. Check free space and try again." }
            finally { onChecking(false) }
        }
    }
    val picker=rememberLauncherForActivityResult(LocalHomePicker()) { tree ->
        if(tree!=null) choose(tree)
    }
    Text("Home",style=MaterialTheme.typography.titleMedium)
    Text(bulkLabel(selection),color=colors.primary,style=MaterialTheme.typography.bodyLarge)
    Text(if(mode==Mode.CHROOT)
        "Keep one live Home on a USB drive or SD card. Includes apps, settings and personal files. Requires root, FUSE and a local drive. System packages and the cache stay internal."
    else "PRoot can use removable storage directly for Documents, Downloads, Pictures, Music, Movies and Videos. These are ordinary unencrypted files. Apps and settings stay internal.",
        color=colors.onSurfaceVariant,style=MaterialTheme.typography.bodyMedium)
    if(mode==Mode.PROOT && (selection.isEmpty() || isPortable(selection))) {
        if(drives.isEmpty()) Text("No compatible removable storage detected.",style=MaterialTheme.typography.bodySmall)
        for((token,label) in drives) if(token!=selection) OutlinedButton({
            scope.launch { onChange(token) }
        },enabled=!checking,modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) { Text(label) }
    }
    if(checking) LinearProgressIndicator(Modifier.fillMaxWidth())
    (error ?: LOST_FOLDER.takeIf { unavailable })?.let { Text(it,color=colors.error) }
    if(mode==Mode.CHROOT || (selection.isNotEmpty() && !isPortable(selection))) OutlinedButton({
        runCatching { picker.launch(null) }.onFailure { error="No Android folder picker is available." }
    },enabled=!checking,modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) {
        Text(if(selection.isEmpty()) "Choose folder on device, SD or USB" else if(mode==Mode.PROOT) "Reconnect original folder" else "Change folder")
    }
    if(selection.isNotEmpty()) TextButton({ choose(null) },enabled=!checking) { Text("Use internal storage") }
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
            if(index==parts.size) return@use block(dir)
            // Keep old manual exports reachable after an upgrade.
            val name=if(index==3 && leaf=="Transfers" &&
                Files.isDirectory(File(dir,"Bulk").toPath(),NOFOLLOW_LINKS)) "Bulk" else parts[index]
            open(File(dir,name),index+1)
        }
    }
    val external=MountedHomes.root(item)
    return if(external==null) open(item.folder,0) else open(external,3)
}

private object BulkPublish {
    private external fun move(stage:ByteArray,target:ByteArray):Int

    fun publish(stage:Path,target:Path) {
        // Link + unlink gives the same exclusive, atomic publication on
        // ordinary filesystems and on the JVM. Use renameat2 on Android
        // devices whose storage policy disallows hard links.
        try {
            Files.createLink(target,stage)
            return
        } catch(_:FileAlreadyExistsException) {
            throw TransferError(DUPLICATE)
        } catch(_:IOException) {
            if(Files.exists(target,NOFOLLOW_LINKS)) throw TransferError(DUPLICATE)
        } catch(_:UnsupportedOperationException) { /* use native publication */ }
        try {
            System.loadLibrary("luminux-bulk")
            when(move(stage.toString().toByteArray(),target.toString().toByteArray())) {
                0 -> return
                EEXIST -> throw TransferError(DUPLICATE)
                else -> throw TransferError("Can’t safely save this file. Check free space and try again.")
            }
        } catch(_:LinkageError) {
            throw TransferError("Safe file transfer is unavailable on this device.")
        }
    }
}

// Android writes only to a private staging name outside the guest rootfs.
// A competing guest file, including a symlink, is never replaced or removed.
internal fun newBulkFile(folder:File,name:String,staging:File=folder,write:(OutputStream)->Unit) {
    require(validBulkName(name))
    val target=File(folder,name).toPath()
    if(Files.exists(target,NOFOLLOW_LINKS)) throw TransferError(DUPLICATE)
    val stage=File(staging,".luminux-bulk-"+UUID.randomUUID()+".partial").toPath()
    val out=Files.newOutputStream(stage,CREATE_NEW,WRITE)
    try {
        out.use(write)
        BulkPublish.publish(stage,target)
    } finally { runCatching { Files.deleteIfExists(stage) } }
}

internal const val BULK_PAGE_SIZE=128
internal data class BulkPage(val names:List<String>,val more:Boolean)
private val pendingDocument=Regex("Luminux-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}[.]partial")
internal fun bulkPage(entries:Sequence<String>,offset:Int):BulkPage {
    val names=entries.filter { validBulkName(it) && !pendingDocument.matches(it) }
        .drop(offset).take(BULK_PAGE_SIZE+1).toList()
    return BulkPage(names.take(BULK_PAGE_SIZE).sorted(),names.size>BULK_PAGE_SIZE)
}

private data class Doc(val uri:Uri,val name:String,val type:String,val bytes:Long?)

internal class ExternalBulk(private val resolver:ContentResolver,token:String,item:Installed,
                            private val control:HomeMoveControl?=null) {
    private val tree=Uri.parse(token)
    private val child=bulkChild(item)

    private fun children(folder:Uri,match:String?=null,offset:Int=0):List<Doc> {
        var skip=offset
        val list=Docs.buildChildDocumentsUriUsingTree(tree,Docs.getDocumentId(folder))
        val columns=arrayOf(Document.COLUMN_DOCUMENT_ID,Document.COLUMN_DISPLAY_NAME,Document.COLUMN_MIME_TYPE,Document.COLUMN_SIZE)
        val result=mutableListOf<Doc>()
        control?.checkpoint()
        resolver.query(list,columns,null,null,null,control?.signal)?.use { cursor ->
            while(cursor.moveToNext()) {
                control?.checkpoint()
                val name=cursor.getString(1) ?: continue
                if(match!=null && name!=match) continue
                if(!validBulkName(name)) continue
                val type=cursor.getString(2) ?: continue
                if(match==null) {
                    if(type==Document.MIME_TYPE_DIR || pendingDocument.matches(name)) continue
                    if(skip>0) { skip--; continue }
                }
                val bytes=if(cursor.isNull(3)) null else cursor.getLong(3).takeIf { it>=0 }
                result.add(Doc(Docs.buildDocumentUriUsingTree(tree,cursor.getString(0)),name,type,bytes))
                if(match!=null || result.size>BULK_PAGE_SIZE) break
            }
            if(match!=null && result.isEmpty() && (cursor.extras.getBoolean(Docs.EXTRA_LOADING) ||
                cursor.extras.containsKey(Docs.EXTRA_ERROR))) throw TransferError(LOST_FOLDER)
        } ?: throw TransferError(LOST_FOLDER)
        return result
    }

    private fun directory(create:Boolean):Uri? {
        val parent=resolver.writableTree(tree,signal=control?.signal)
        val found=children(parent,child).firstOrNull()
        if(found!=null) {
            if(found.type!=Document.MIME_TYPE_DIR) throw TransferError(DUPLICATE)
            return found.uri
        }
        if(!create) return null
        return Docs.createDocument(resolver,parent,Document.MIME_TYPE_DIR,child) ?: throw TransferError(FORMAT)
    }

    private fun directory()=checkNotNull(directory(true))

    // An absent folder on a reachable tree is distinct from a failed query.
    private fun findHomeDirectory(create:Boolean):Uri? {
        val parent=directory(create) ?: return null
        return children(parent,"Home").firstOrNull()?.let {
            require(it.type==Document.MIME_TYPE_DIR)
            it.uri
        } ?: if(create) {
            checkNotNull(Docs.createDocument(resolver,parent,Document.MIME_TYPE_DIR,"Home"))
        } else null
    }

    private fun homeDirectory(create:Boolean)=findHomeDirectory(create) ?: throw TransferError(LOST_FOLDER)

    fun checkLiveFolder() {
        control?.step(MoveStep.FOLDER)
        resolver.writableTree(tree,signal=control?.signal)
        control?.checkpoint()
    }

    fun openLive(ref:LiveRef,create:Boolean):ParcelFileDescriptor {
        control?.step(MoveStep.FOLDER)
        val parent=homeDirectory(create)
        val existing=children(parent,ref.name).singleOrNull()
        val uri=if(create) {
            check(existing==null)
            control?.step(MoveStep.CREATE)
            checkNotNull(Docs.createDocument(resolver,parent,MIME,ref.name))
        } else checkNotNull(existing?.takeUnless { it.type==Document.MIME_TYPE_DIR }?.uri)
        // Request a seekable document. Never resolve a provider path on the
        // host, truncate an existing file or accept an auto-renamed document.
        check(children(parent,ref.name).single().uri==uri)
        control?.step(MoveStep.OPEN)
        return checkNotNull(resolver.openFileDescriptor(uri,"rw",control?.signal)).also { fd ->
            try {
                control?.checkpoint()
                val st=Os.fstat(fd.fileDescriptor)
                check(S_ISREG(st.st_mode) && (if(create) st.st_size==0L else st.st_size>0L))
                // A stale document may still answer fstat from cached metadata.
                // Confirm real random access without advancing the shared offset.
                if(!create) check(Os.pread(fd.fileDescriptor,ByteArray(1),0,1,0L)==1)
            } catch(e:Exception) { fd.close(); throw e }
        }
    }

    fun discardLive(ref:LiveRef) {
        // A cancelled local staging pass may never have created either
        // folder. A failed provider query still throws and retains the grant.
        val parent=findHomeDirectory(false) ?: return
        val doc=children(parent,ref.name).singleOrNull() ?: return
        check(doc.type!=Document.MIME_TYPE_DIR && Docs.deleteDocument(resolver,doc.uri))
    }

    fun homeDisk(create:Boolean):HomeDisk {
        val volume=homeDirectory(create)
        return object:HomeDisk {
            private fun find(name:String):Uri? {
                val entry=children(volume,name).firstOrNull() ?: return null
                check(entry.type!=Document.MIME_TYPE_DIR)
                return entry.uri
            }
            override fun create(name:String):OutputStream {
                check(find(name)==null)
                val fresh=checkNotNull(Docs.createDocument(resolver,volume,MIME,name))
                try {
                    check(find(name)==fresh)
                    // External Home needs a real, syncable file. A pipe can
                    // acknowledge a write before the removable drive does.
                    val handle=checkNotNull(resolver.openFileDescriptor(fresh,"rw"))
                    return object:ParcelFileDescriptor.AutoCloseOutputStream(handle) {
                        override fun close() {
                            try {
                                flush()
                                handle.fileDescriptor.sync()
                            } finally { super.close() }
                        }
                    }
                } catch(e:Exception) {
                    runCatching { Docs.deleteDocument(resolver,fresh) }
                    throw e
                }
            }
            override fun read(name:String)=checkNotNull(resolver.openInputStream(checkNotNull(find(name))))
            override fun remove(name:String) {
                find(name)?.let { Docs.deleteDocument(resolver,it) }
            }
        }
    }

    fun page(offset:Int)=bulkPage(children(directory(),offset=offset).asSequence().map { it.name },0)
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

    fun list(linux:Boolean=false):List<String> = page(linux,0).names
    fun page(linux:Boolean,offset:Int):BulkPage {
        require(offset>=0)
        if(!linux && token.isNotEmpty()) return access { it.page(offset) }
        return guestFolder(item,if(linux) "Android" else "Transfers") { dir ->
            Files.newDirectoryStream(dir.toPath()).use { entries ->
                bulkPage(entries.asSequence().filter { Files.isRegularFile(it,NOFOLLOW_LINKS) }
                    .map { it.fileName.toString() },offset)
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
            val live=MountedHomes.root(item)!=null
            newBulkFile(dir,name,if(live) dir else item.folder) { out ->
                copyBulk(input,out,bytes,{ if(live) dir.usableSpace else item.folder.usableSpace-CACHE_RESERVE_BYTES },tick)
            }
        }

    fun save(name:String,input:InputStream,bytes:Long?,tick:(Long)->Unit) {
        require(validBulkName(name))
        if(token.isEmpty()) saveLinux("Transfers",name,input,bytes,tick)
        else access { it.write(name) { out -> copyBulk(input,out,bytes,tick=tick) } }
    }

    fun fromLinux(name:String,tick:(Long)->Unit) {
        require(validBulkName(name))
        guestInput("Android",name) { input,bytes -> save(name,input,bytes,tick) }
    }

    fun toLinux(name:String,tick:(Long)->Unit) {
        require(validBulkName(name))
        val consume={ input:InputStream,bytes:Long? -> saveLinux("Android",name,input,bytes,tick) }
        if(token.isEmpty()) guestInput("Transfers",name,consume)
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
    var offset by remember(store) { mutableIntStateOf(0) }
    var more by remember(store) { mutableStateOf(false) }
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
                status=Homes.transfer(item) {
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
    fun browse(sourceLinux:Boolean,start:Int=0) {
        files=emptyList()
        offset=start
        more=false
        linux=sourceLinux
        transfer {
            val page=store.page(sourceLinux,start)
            files=page.names
            more=page.more
            when {
                files.isEmpty() -> if(start==0) "This folder has no supported files." else "No more files."
                sourceLinux -> "Choose a file to export."
                else -> "Choose a file to copy to ~/Android."
            }
        }
    }
    val importFile=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if(uri!=null) {
            files=emptyList()
            more=false
            offset=0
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
                "Saved $name."
            }
        }
    }
    AlertDialog(
        onDismissRequest={ if(!busy) onClose() },
        title={ Text("File transfer") },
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
                if(!busy && (offset>0 || more)) {
                    Text("Page "+(1+offset/BULK_PAGE_SIZE),style=MaterialTheme.typography.labelLarge)
                    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween) {
                        TextButton({ browse(linux,offset-BULK_PAGE_SIZE) },enabled=offset>0) { Text("Previous") }
                        TextButton({ browse(linux,offset+BULK_PAGE_SIZE) },enabled=more) { Text("Next") }
                    }
                }
                for(name in files) {
                    TextButton({
                        transfer { tick ->
                            if(linux) store.fromLinux(name,tick) else store.toLinux(name,tick)
                            if(linux) "Saved $name." else "Saved to ~/Android/$name"
                        }
                    },enabled=!busy,modifier=button) { Text(name) }
                }
            }
        },
        confirmButton={ TextButton(onClose,enabled=!busy) { Text("Done") } }
    )
}
