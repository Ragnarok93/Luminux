// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.content.SharedPreferences
import android.text.format.Formatter
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

// Let a pending limit change or clear finish across rotation and tab changes.
internal class CacheSettingsModel(private val app:Context, private val item:Installed?=null) : ViewModel() {
    private val cache by lazy {
        if (item == null) {
            legacyCacheLimit(app)
            StorageCache(app)
        } else StorageCache(app,item)
    }
    var usage by mutableStateOf<CacheSnapshot?>(null)
        private set
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set

    var defaultGB by mutableIntStateOf(if(item==null) defaultCacheLimit(app) else DEFAULT_CACHE_GB)
        private set
    var savingDefault by mutableStateOf(false)
        private set
    var defaultError by mutableStateOf(false)
        private set

    fun resizeDefault(gb:Int) {
        if(item!=null || savingDefault) return
        savingDefault=true
        defaultError=false
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { setDefaultCacheLimit(app,gb) }
                defaultGB=gb
            } catch(cancelled:CancellationException) {
                throw cancelled
            } catch(_:Exception) {
                defaultError=true
            } finally {
                savingDefault=false
            }
        }
    }

    fun refresh() {
        if(item==null && !savingDefault) defaultGB=defaultCacheLimit(app)
        update("Couldn’t check cache usage.") { snapshot() }
    }
    fun resize(gb: Int) = update("Couldn’t update the cache limit.") { setLimit(gb) }
    fun clearDownloads() = update("Couldn’t clear all cached downloads.") { clear() }

    private fun update(failure: String, operation: StorageCache.() -> CacheSnapshot) {
        if (busy) return
        busy = true
        error = null
        viewModelScope.launch {
            try {
                usage = withContext(Dispatchers.IO) { cache.operation() }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                // A filesystem change may have partially succeeded. Never retry deletion automatically.
                usage = null
                error = failure
            } finally {
                busy = false
            }
        }
    }
}

@Composable
internal fun CacheSettings(item:Installed?=null) {
    val app = LocalContext.current.applicationContext
    val model = viewModel(key = "cache-" + (item?.folder?.name ?: "defaults")) { CacheSettingsModel(app,item) }
    val resumed = (LocalActivity.current as? MainActivity)?.resumed ?: true
    LaunchedEffect(model, resumed) { if (resumed) model.refresh() }
    Column(Modifier.fillMaxWidth().background(colors.surface).padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if(item==null) {
            Text("Default for new systems", style=MaterialTheme.typography.labelLarge, color=colors.onSurfaceVariant)
            Text("${model.defaultGB} GB", color=colors.primary,
                style=MaterialTheme.typography.headlineMedium, fontWeight=FontWeight.Bold)
            Text("Each system has its own cache. Change an installed system’s limit in Storage settings.",
                style=MaterialTheme.typography.bodyMedium, color=colors.onSurfaceVariant)
            CacheSizes(model.defaultGB,model.savingDefault,model::resizeDefault)
            if(model.defaultError) Text("Couldn’t save the default. Check free space and try again.",color=colors.error)
            HorizontalDivider()
            Text("Shared downloads from earlier versions", style=MaterialTheme.typography.labelLarge)
        }
        val usage = model.usage
        val error = model.error
        when {
            error != null -> {
                Text(error, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = colors.error)
                Text("Your installed systems are safe. Check free space and reload to see the current cache.",
                    style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
                OutlinedButton(onClick = model::refresh) { Text("Reload storage details") }
            }
            usage == null -> Text("Checking storage…", color = colors.onSurfaceVariant)
            else -> CacheControls(usage, model.busy, model::resize, model::clearDownloads, legacy = item == null)
        }
    }
}

@Composable
internal fun CacheControls(usage: CacheSnapshot, busy: Boolean, resize: (Int) -> Unit, clear: () -> Unit, legacy:Boolean=false) {
    val context = LocalContext.current
    val limit = usage.limitGB * 1_000_000_000L
    val used = Formatter.formatShortFileSize(context, usage.usedBytes)
    val free = Formatter.formatShortFileSize(context, usage.freeBytes)
    val reused = Formatter.formatShortFileSize(context, usage.reusedBytes)
    val files = if (usage.entries == 1) "1 file" else "${usage.entries} files"
    val hits = if (usage.hits == 1L) "1 cache hit" else "${usage.hits} cache hits"
    var confirmClear by rememberSaveable { mutableStateOf(false) }
    var smallerLimit by rememberSaveable { mutableStateOf<Int?>(null) }

    if (!legacy) {
        Text("Cache limit",style=MaterialTheme.typography.labelLarge,color=colors.onSurfaceVariant)
        Text("${usage.limitGB} GB",color=colors.primary,
            style=MaterialTheme.typography.headlineMedium,fontWeight=FontWeight.Bold)
        Text("This system keeps verified downloads on internal storage. Space is used only as needed.",
            style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
        CacheSizes(usage.limitGB,busy) { size ->
            if(usage.usedBytes > size * 1_000_000_000L) smallerLimit=size
            else resize(size)
        }
        LinearProgressIndicator(progress = { (usage.usedBytes.toFloat() / limit).coerceIn(0f, 1f) },
            modifier = Modifier.fillMaxWidth())
    }
    Text(if (busy) "Updating storage…" else "$files cached ($used) · $free free on device",
        Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        color = colors.onSurface, style = MaterialTheme.typography.bodyMedium)
    Text("$hits · $reused reused", style = MaterialTheme.typography.bodyMedium,
        color = colors.onSurfaceVariant)
    if (!legacy && usage.freeBytes - CACHE_RESERVE_BYTES < limit - usage.usedBytes) {
        Text("Available storage may limit how many downloads Luminux keeps.",
            style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
    }
    OutlinedButton(onClick = { confirmClear = true }, enabled = !busy && (usage.entries > 0 || usage.hits > 0),
        modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("Clear cache") }

    if (confirmClear || smallerLimit != null) {
        val target = smallerLimit
        fun dismiss() {
            confirmClear = false
            smallerLimit = null
        }
        AlertDialog(onDismissRequest = ::dismiss,
            title = { Text(if (target == null) "Clear cache?" else "Reduce cache to $target GB?") },
            text = {
                val action = when {
                    target != null -> "This removes cached downloads to fit the smaller limit."
                    usage.entries == 0 -> "This resets cache activity."
                    else -> "This removes cached downloads ($used) and resets cache activity."
                }
                Text("$action Your installations, apps and personal files stay in place.",
                    Modifier.verticalScroll(rememberScrollState()))
            },
            dismissButton = { TextButton(onClick = ::dismiss) { Text("Cancel") } },
            confirmButton = {
                TextButton(onClick = {
                    dismiss()
                    if (target == null) clear() else resize(target)
                }, enabled = !busy) { Text(if (target == null) "Clear" else "Reduce") }
            })
    }
}

@Composable
internal fun CacheSizes(limitGB:Int, busy:Boolean=false, change:(Int)->Unit) {
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val chipWidth = 60.dp + 22.dp * LocalDensity.current.fontScale
        val columns = (maxWidth / chipWidth).toInt().coerceIn(1, 4)
        Column(Modifier.selectableGroup()) {
            cacheLimitsGB.chunked(columns).forEach { row ->
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    row.forEach { size ->
                        val selected = limitGB == size
                        FilterChip(selected = selected, enabled = !busy, onClick = {
                            if (!selected) change(size)
                        }, leadingIcon = if (selected) {
                            { Icon(Icons.Rounded.Check, null, Modifier.size(16.dp)) }
                        } else null, label = { Text("$size") },
                            modifier = Modifier.weight(1f).heightIn(min = 48.dp)
                                .semantics { contentDescription = "$size gigabytes" })
                    }
                }
            }
        }
    }
}

@Composable
internal fun rememberBulkSelection(item:Installed):String {
    val app=LocalContext.current.applicationContext
    val prefs=remember(app,item.folder) { storagePreferences(app,item) }
    var selection by remember(prefs) { mutableStateOf(selectedBulk(app,item)) }
    DisposableEffect(prefs) {
        val listener=SharedPreferences.OnSharedPreferenceChangeListener { _,_ ->
            selection=selectedBulk(app,item)
        }
        prefs.registerOnSharedPreferenceChangeListener(listener)
        selection=selectedBulk(app,item)
        onDispose { prefs.unregisterOnSharedPreferenceChangeListener(listener) }
    }
    return selection
}

@Composable
internal fun rememberHomeChoice(item:Installed):HomeSelection {
    val app=LocalContext.current.applicationContext
    var result by remember(item.folder) { mutableStateOf(homeSelection(app,item)) }
    DisposableEffect(item.folder) {
        val prefs=storagePreferences(app,item)
        val listener=SharedPreferences.OnSharedPreferenceChangeListener { _,_ -> result=homeSelection(app,item) }
        prefs.registerOnSharedPreferenceChangeListener(listener)
        result=homeSelection(app,item)
        onDispose { prefs.unregisterOnSharedPreferenceChangeListener(listener) }
    }
    return result
}

@Composable
internal fun InstanceStorage(item:Installed) {
    var open by rememberSaveable(item.folder.name) { mutableStateOf(false) }
    OutlinedButton(onClick={ open=true },modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) {
        Text("Storage settings")
    }
    if (open) {
        val app=LocalContext.current.applicationContext
        val choice=rememberHomeChoice(item)
        val selection=if(choice.queued) choice.destination else choice.token
        val session=Sessions.live[item.folder]
        var selecting by remember(item.folder) { mutableStateOf(false) }
        val choosingBulk=selecting || item.folder in Homes.working
        var target by remember(item.folder) { mutableStateOf<String?>(null) }
        val scope=rememberCoroutineScope()
        var error by remember(item.folder) { mutableStateOf<String?>(null) }
        fun change(next:String) {
            selecting=true
            error=null
            scope.launch {
                try { Homes.change(app,item,next) }
                catch(e:CancellationException) { throw e }
                catch(e:Exception) { error=storageError(e) }
                finally { selecting=false }
            }
        }
        AlertDialog(
            onDismissRequest={ if(!choosingBulk) open=false },
            title={ Text("Storage settings") },
            text={
                Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                    verticalArrangement=Arrangement.spacedBy(12.dp)) {
                    Text(item.name+" · "+item.folder.name.takeLast(6),style=MaterialTheme.typography.titleMedium)
                    BulkPicker(selection,choosingBulk,{ selecting=it },item.mode) { token -> target=token }
                    if(choice.live || isPortable(choice.token)) {
                        Text((if(choice.live) "Live encrypted Home. " else "")+
                            "End the session and wait for Home to close, then eject the drive in Android before unplugging.")
                        if(session?.externalHome==true && session.exit==null) OutlinedButton({
                            open=false
                            session.confirmEnd=true
                        },enabled=!choosingBulk && !session.ending) { Text("End session and release Home") }
                    }
                    if(choice.legacy) Text(if(item.mode==Mode.CHROOT)
                        "Your first chroot launch will convert the old archive directly on the drive. Allow space for the conversion."
                        else LEGACY_PORTABLE)
                    if(choice.pending!=null) {
                        val running=session!=null && session.exit==null
                        Text((if(running && choice.queued) "Home will move when this session ends." else "Home move pending.")+
                            "\nCurrent location · "+bulkLabel(choice.token)+"\nDestination · "+bulkLabel(choice.destination))
                        if(!running && choice.error==null)
                            TextButton({ change(choice.destination) },enabled=!choosingBulk) { Text("Finish move") }
                        TextButton({
                            if(running) change(choice.token)
                            else Homes.cancelPending(app,item)
                            error=null
                        },enabled=!choosingBulk && session?.ending!=true) { Text("Cancel move") }
                    }
                    (error ?: choice.error)?.let {
                        Text(it,color=colors.error)
                        if(session==null || session.exit!=null)
                            TextButton({ change(choice.destination) },enabled=!choosingBulk) { Text("Retry move") }
                    }
                    val previous=rememberBulkSelection(item)
                    if(item.mode==Mode.CHROOT && previous.isNotEmpty() && choice.token.isEmpty() && choice.pending==null)
                        TextButton({target=previous},enabled=!choosingBulk) { Text("Use previous file transfer folder for Home") }
                    AndroidFilesSettings(item,enabled=!choosingBulk)
                    HorizontalDivider()
                    CacheSettings(item)
                }
            },
            confirmButton={ TextButton(onClick={open=false},enabled=!choosingBulk) { Text("Done") } }
        )
        target?.let { next ->
            val active=session!=null && session.exit==null
            AlertDialog(onDismissRequest={target=null},title={Text("Move Home?")},
                text={Text((if(isPortable(choice.token) || isPortable(next))
                    "Move your six personal folders to " else
                    "Move files, hidden settings, browser profiles, Reef apps and Windows drive C to ")+bulkLabel(next)+
                    ". "+(if(active) "Your session will stay open. The move starts when it ends. " else "")+
                    (if(isPortable(next)) "These folders are in app-specific storage and can be removed on uninstall. "
                    else if(next.isNotEmpty()) "Keep the drive connected. The new volume needs root and FUSE. Clearing Luminux data or uninstalling it removes the encryption key. " else "")+
                    "Back up important files first. Linux system packages stay internal.",
                    Modifier.verticalScroll(rememberScrollState()))},
                confirmButton={TextButton({target=null;change(next)},enabled=!choosingBulk) {
                    Text(if(active) "Move when session ends" else "Move Home")
                }},
                dismissButton={TextButton({target=null}) { Text("Cancel") }})
        }
    }
}
