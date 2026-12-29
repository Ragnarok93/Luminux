// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS

internal val desktopScales=listOf(100,120,125,150,200)

internal fun scaledWorkspace(size:DesktopSize,percent:Int):String {
    require(percent in desktopScales)
    fun logical(pixels:Int)=(pixels*100+percent/2)/percent
    return "${logical(size.width)} × ${logical(size.height)}"
}

// One shared desktop per session. Keep the last *confirmed* output scale and
// finish the request even if the user closes the dialog or rotates the phone.
internal class DesktopControls(private val dir:File,private val scope:CoroutineScope) {
    var captureOnClick by mutableStateOf(false)
    var scale by mutableIntStateOf(100)
        private set
    var applying by mutableStateOf(false)
        private set
    var failed by mutableStateOf(false)
        private set
    private var sequence=0L

    fun change(percent:Int) {
        require(percent in desktopScales)
        if(applying || (percent==scale && !failed)) return
        request("scale-$percent") { scale=percent; true }
    }

    fun resize(resolution:Resolution,actual:()->DesktopSize) {
        if(applying || actual()==resolution.standard) return
        request("mode-${resolution.height}") {
            // Report success only after the bridge has delivered the new mode.
            while(actual()!=resolution.standard) delay(30)
            true
        }
    }

    private fun request(option:String,confirm:suspend ()->Boolean) {
        applying=true
        failed=false
        val base="test-$option-${++sequence}"
        scope.launch(Dispatchers.IO) {
            fun path(ext:String)=File(dir,"$base.$ext").toPath()
            try {
                Files.createFile(path("request"))
                val accepted=withTimeoutOrNull(8000L) {
                    while(!Files.isRegularFile(path("done"),NOFOLLOW_LINKS)) {
                        if(Files.isRegularFile(path("failed"),NOFOLLOW_LINKS)) return@withTimeoutOrNull false
                        delay(100)
                    }
                    confirm()
                }
                if(accepted!=true) failed=true
            } catch(e:CancellationException) {
                throw e
            } catch(_:Exception) {
                failed=true
            } finally {
                for(ext in listOf("request","done","failed")) runCatching { Files.deleteIfExists(path(ext)) }
                applying=false
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable internal fun DesktopControlsPanel(link:DesktopLink) {
    val controls=link.controls
    HorizontalDivider()
    if(link.wayland) {
        Text("Live resolution",style=MaterialTheme.typography.titleMedium)
        FlowRow(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
            for(option in Resolution.entries) {
                FilterChip(selected=option.standard==link.size,
                    onClick={ controls.resize(option) { link.size } },
                    enabled=link.ready && !controls.applying,label={Text("${option.height}p")})
            }
        }
    }
    Text(if(link.wayland) "Desktop scale" else "X11 DPI",style=MaterialTheme.typography.titleMedium)
    FlowRow(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
        for(percent in desktopScales) {
            FilterChip(selected=percent==controls.scale,onClick={controls.change(percent)},
                enabled=link.ready && !controls.applying,label={Text("$percent%")})
        }
    }
    val detail=when {
        controls.applying -> "Updating display…"
        controls.failed -> "Display change unconfirmed. Retry or rerun desktop setup to update the desktop tools."
        link.wayland -> "${scaledWorkspace(link.size,controls.scale)} logical pixels on both screens. Capture at ${link.size.geometry}."
        else -> "${96*controls.scale/100} DPI on both screens. Some X11 apps read DPI only at launch."
    }
    Text(detail,style=MaterialTheme.typography.bodySmall)
    Row(Modifier.fillMaxWidth().heightIn(min=48.dp)
        .toggleable(controls.captureOnClick,role=Role.Switch,onValueChange={ controls.captureOnClick=it }),
        verticalAlignment=Alignment.CenterVertically) {
        Text("Capture mouse on click",Modifier.weight(1f))
        Switch(controls.captureOnClick,null)
    }
    Text("The Linux pointer replaces the Android arrow inside the desktop. Enable capture to keep the mouse inside until you press Esc or tap the screen. Tap with two fingers for right-click, slide to scroll, or pinch to zoom in supported apps.",
        style=MaterialTheme.typography.bodySmall)
}
