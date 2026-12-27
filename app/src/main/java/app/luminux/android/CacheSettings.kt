// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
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
internal class CacheSettingsModel(app: Context) : ViewModel() {
    private val cache by lazy { StorageCache(app) }
    var usage by mutableStateOf<CacheSnapshot?>(null)
        private set
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set

    fun refresh() = update("Couldn’t check cache usage.") { snapshot() }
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
internal fun CacheSettings() {
    val app = LocalContext.current.applicationContext
    val model = viewModel { CacheSettingsModel(app) }
    val resumed = (LocalActivity.current as? MainActivity)?.resumed ?: true
    LaunchedEffect(model, resumed) { if (resumed) model.refresh() }
    Column(Modifier.fillMaxWidth().background(colors.surface).padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)) {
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
            else -> CacheControls(usage, model.busy, model::resize, model::clearDownloads)
        }
    }
}

@Composable
internal fun CacheControls(usage: CacheSnapshot, busy: Boolean, resize: (Int) -> Unit, clear: () -> Unit) {
    val context = LocalContext.current
    val limit = usage.limitGB * 1_000_000_000L
    val used = Formatter.formatShortFileSize(context, usage.usedBytes)
    val free = Formatter.formatShortFileSize(context, usage.freeBytes)
    val reused = Formatter.formatShortFileSize(context, usage.reusedBytes)
    val files = if (usage.entries == 1) "1 file" else "${usage.entries} files"
    val hits = if (usage.hits == 1L) "1 cache hit" else "${usage.hits} cache hits"
    var confirmClear by rememberSaveable { mutableStateOf(false) }
    var smallerLimit by rememberSaveable { mutableStateOf<Int?>(null) }

    Text("Cache limit", style = MaterialTheme.typography.labelLarge, color = colors.onSurfaceVariant)
    Text("${usage.limitGB} GB", color = colors.primary,
        style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
    Text("Luminux reuses verified Linux downloads for future installs. The limit doesn’t reserve space.",
        style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant)
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val chipWidth = 60.dp + 22.dp * LocalDensity.current.fontScale
        val columns = (maxWidth / chipWidth).toInt().coerceIn(1, 4)
        Column(Modifier.selectableGroup()) {
            cacheLimitsGB.chunked(columns).forEach { row ->
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    row.forEach { size ->
                        val selected = usage.limitGB == size
                        FilterChip(selected = selected, enabled = !busy, onClick = {
                            if (!selected) {
                                if (usage.usedBytes > size * 1_000_000_000L) smallerLimit = size
                                else resize(size)
                            }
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
    LinearProgressIndicator(progress = { (usage.usedBytes.toFloat() / limit).coerceIn(0f, 1f) },
        modifier = Modifier.fillMaxWidth())
    Text(if (busy) "Updating storage…" else "$files cached ($used) · $free free on device",
        Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        color = colors.onSurface, style = MaterialTheme.typography.bodyMedium)
    Text("$hits · $reused reused", style = MaterialTheme.typography.bodyMedium,
        color = colors.onSurfaceVariant)
    if (usage.freeBytes - CACHE_RESERVE_BYTES < limit - usage.usedBytes) {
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
