// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentResolver
import android.net.Uri
import android.provider.OpenableColumns
import android.system.Os
import android.system.OsConstants
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*
import java.io.*
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.util.UUID

private const val CLIP_LIMIT=262144
private const val DOCUMENT_LIMIT=268435456
private val shareName=Regex("[A-Za-z0-9_.,+@() -]{1,160}")
internal fun validShareName(name:String)=shareName.matches(name) && name[0]!='.' && name[0]!='-'
internal fun transferName(name:String):String {
    val safe=name.replace(Regex("[^A-Za-z0-9_.,+@() -]"),"_")
        .trimStart(' ','.','-').take(160).trimEnd()
    return safe.ifEmpty { "Document" }
}

internal fun copyLimited(input:InputStream,output:OutputStream,limit:Int) {
    val buffer=ByteArray(65536)
    var remaining=limit
    while(true) {
        val n=input.read(buffer,0,minOf(remaining+1,buffer.size))
        if(n<0) return
        if(n>remaining) throw TransferError("This item exceeds the transfer limit.")
        output.write(buffer,0,n)
        remaining-=n
    }
}

// Only private, per-request names are opened from Android. The directory
// belongs to the active session. Linux interprets its own home directory.
private class Exchange(private val dir:File) {
    private fun read(path:File,limit:Int,out:OutputStream) {
        val fd=Os.open(path.path,OsConstants.O_RDONLY or closeOnExecFlag or
            OsConstants.O_NOFOLLOW or OsConstants.O_NONBLOCK,0)
        try {
            val stat=Os.fstat(fd)
            check(OsConstants.S_ISREG(stat.st_mode) && stat.st_nlink==1L)
            if(stat.st_size>limit) throw TransferError("This item exceeds the transfer limit.")
            FileInputStream(fd).use { copyLimited(it,out,limit) }
        } finally { if(fd.valid()) Os.close(fd) }
    }

    private suspend fun request(action:String,name:String?=null,input:InputStream?=null,
                                consume:(File)->Unit={}) {
        val token=UUID.randomUUID().toString().replace("-","")
        fun file(ext:String)=File(dir,"share-$action-$token.$ext")
        fun exists(ext:String)=Files.isRegularFile(file(ext).toPath(),NOFOLLOW_LINKS)
        fun output(ext:String)=Files.newOutputStream(file(ext).toPath(),java.nio.file.StandardOpenOption.CREATE_NEW)
        try {
            if(name!=null) {
                require(validShareName(name))
                output("name").use { it.write(name.toByteArray()) }
            }
            if(input!=null) output("data").use {
                copyLimited(input,it,if(action=="copy") CLIP_LIMIT else DOCUMENT_LIMIT)
            }
            currentCoroutineContext().ensureActive()
            Files.createFile(file("request").toPath())
            withTimeoutOrNull(if(action=="import" || action=="export") 60000L else 9000L) {
                while(!exists("done")) {
                    when {
                        exists("missing") -> throw TransferError("Rerun desktop setup to add clipboard tools.")
                        exists("empty") -> throw TransferError("The Linux clipboard has no text.")
                        exists("exists") -> throw TransferError("This file already exists in ~/Android. Rename it before retrying.")
                        exists("failed") -> throw TransferError("Linux could not complete the transfer. Check storage and permissions.")
                        else -> delay(100)
                    }
                }
            } ?: throw TransferError("Linux did not respond. Check that the desktop is running.")
            consume(file("result"))
        } finally {
            for(ext in listOf("request","done","failed","empty","missing","exists","data","name","result"))
                runCatching { Files.deleteIfExists(file(ext).toPath()) }
        }
    }

    suspend fun copy(text:String) {
        if(text.isEmpty()) throw TransferError("The Android clipboard has no text.")
        request("copy",input=text.byteInputStream())
    }
    suspend fun text(action:String):String {
        val bytes=ByteArrayOutputStream()
        request(action) { read(it,CLIP_LIMIT,bytes) }
        return bytes.toByteArray().decodeToString(throwOnInvalidSequence=true)
    }
    suspend fun send(resolver:ContentResolver,uri:Uri):String {
        require(uri.scheme=="content")
        val name=transferName(resolver.query(uri,arrayOf(OpenableColumns.DISPLAY_NAME),null,null,null)
            ?.use { if(it.moveToFirst()) it.getString(0) else null } ?: "Document")
        checkNotNull(resolver.openInputStream(uri)).use { request("import",name,it) }
        return name
    }
    suspend fun save(resolver:ContentResolver,uri:Uri,name:String) {
        require(uri.scheme=="content")
        request("export",name) { result ->
            checkNotNull(resolver.openOutputStream(uri,"wt")).use { read(result,DOCUMENT_LIMIT,it) }
        }
    }
}

@Composable
internal fun DesktopSharing(console:Console) {
    val dir=console.exchangeDir ?: return
    val context=LocalContext.current
    val scope=rememberCoroutineScope()
    val exchange=remember(dir) { Exchange(dir) }
    val clipboard=context.getSystemService(ClipboardManager::class.java)
    var opened by rememberSaveable(dir.name) { mutableStateOf(false) }
    var selected by rememberSaveable(dir.name) { mutableStateOf("") }
    var files by remember(dir) { mutableStateOf(emptyList<String>()) }
    var busy by remember(dir) { mutableStateOf(false) }
    var status by remember(dir) { mutableStateOf("") }
    fun runTransfer(block:suspend ()->String) {
        if(busy || console.exit!=null) return
        busy=true
        status="Transferring…"
        scope.launch {
            try { status=block() }
            catch(e:CancellationException) { throw e }
            catch(e:TransferError) { status=e.explanation }
            catch(_:Exception) { status="Transfer failed. Check access and free space, then retry." }
            finally { busy=false }
        }
    }
    val pick=rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if(uri!=null) runTransfer {
            val name=withContext(Dispatchers.IO) { exchange.send(context.contentResolver,uri) }
            files=emptyList()
            "Saved to ~/Android/$name"
        }
    }
    val save=rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/octet-stream")) { uri ->
        val name=selected
        selected=""
        if(uri!=null && validShareName(name)) runTransfer {
            withContext(Dispatchers.IO) { exchange.save(context.contentResolver,uri,name) }
            "Saved $name to Android."
        }
    }
    OutlinedButton({ opened=true },enabled=console.exit==null) { Text("Clipboard and files") }
    if(!opened) return
    AlertDialog(onDismissRequest={ if(!busy) opened=false },
        title={ Text("Clipboard and files") },
        text={ Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)) {
            Text("Replace either clipboard with a copy of the other. Text only, up to 256 KiB.")
            OutlinedButton({ runTransfer {
                val data=clipboard.primaryClip
                val text=if(data!=null && data.itemCount>0) data.getItemAt(0).text?.toString() else null
                withContext(Dispatchers.IO) { exchange.copy(text.orEmpty()) }
                "Copied text to Linux."
            } },enabled=!busy) { Text("Copy Android text to Linux") }
            OutlinedButton({ runTransfer {
                val text=withContext(Dispatchers.IO) { exchange.text("paste") }
                clipboard.setPrimaryClip(ClipData.newPlainText("Linux text",text))
                "Copied text to Android."
            } },enabled=!busy) { Text("Copy Linux text to Android") }
            HorizontalDivider()
            FilledTonalButton({ opened=false; console.bulkOpen=true },enabled=!busy) { Text("Bulk files") }
            Text("Use Bulk files for large transfers to your saved location. Individual shares below support up to 256 MiB from ~/Android.")
            OutlinedButton({ pick.launch(arrayOf("*/*")) },enabled=!busy) { Text("Send a file to Linux") }
            OutlinedButton({ runTransfer {
                val names=withContext(Dispatchers.IO) { exchange.text("list").lines().filter(::validShareName).take(256) }
                files=names
                if(names.isEmpty()) "No files found in ~/Android." else "Choose a file to save on Android."
            } },enabled=!busy) { Text("Browse Linux files") }
            if(busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            if(status.isNotBlank()) Text(status,style=MaterialTheme.typography.bodyMedium)
            for(name in files) TextButton({ selected=name; save.launch(name) },
                enabled=!busy,modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) { Text(name) }
        } },
        confirmButton={ TextButton({ opened=false },enabled=!busy) { Text("Done") } })
}
