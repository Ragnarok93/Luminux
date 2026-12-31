// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.os.Build
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

@Composable
internal fun LapdockDialog(batteries:DesktopBattery,dismiss:()->Unit) {
    DisposableEffect(batteries) {
        batteries.inspect(true)
        onDispose { batteries.inspect(false) }
    }
    // Don't let a second click aimed at Cutefish commit a source change.
    var ready by remember(batteries) { mutableStateOf(false) }
    LaunchedEffect(batteries) { delay(450); ready=true }
    LapdockPicker(batteries.sources,batteries.selected,batteries.scanning,ready,
        refresh={ batteries.inspect(true) },dismiss=dismiss) {
        batteries.select(it)
        dismiss()
    }
}

@Composable
internal fun LapdockPicker(sources:List<DockSource>,selected:String,scanning:Boolean,ready:Boolean,
                           refresh:()->Unit,dismiss:()->Unit,save:(String)->Unit) {
    var choice by rememberSaveable(selected) { mutableStateOf(selected) }
    val automatic=chooseDock(sources,DOCK_AUTO)
    val reporting=sources.filter { it.reading!=null }
    val selectable=choice==DOCK_AUTO || choice==DOCK_OFF || reporting.any { it.key==choice }
    val supported=Build.VERSION.SDK_INT>=31
    AlertDialog(
        onDismissRequest=dismiss,
        title={ Text("Lapdock battery") },
        text={
            Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(10.dp)) {
                Text(when {
                    !supported -> "Android 12 or later is required to read an accessory battery. Your phone battery is still available."
                    scanning -> "Checking connected devices…"
                    reporting.isEmpty() -> "Android is not reporting a battery level for any connected input device. Check the lapdock’s own battery display."
                    else -> "Only select a device if its charge matches your lapdock. The phone battery is shown separately."
                })
                if(supported) {
                    Column(Modifier.fillMaxWidth().selectableGroup()) {
                        @Composable
                        fun option(key:String,title:String,detail:String) {
                            Row(Modifier.fillMaxWidth().heightIn(min=56.dp)
                                .selectable(choice==key,role=Role.RadioButton,onClick={choice=key})
                                .padding(vertical=6.dp),verticalAlignment=Alignment.CenterVertically) {
                                RadioButton(selected=choice==key,onClick=null)
                                Column(Modifier.weight(1f).padding(start=12.dp)) {
                                    Text(title,style=MaterialTheme.typography.titleMedium)
                                    Text(detail,style=MaterialTheme.typography.bodyMedium,
                                        color=MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                        option(DOCK_AUTO,"Automatic",automatic?.let { "Lapdock detected · ${it.percent}%" }
                            ?: "Show a recognized lapdock when it reports a charge.")
                        option(DOCK_OFF,"Phone only","Hide the lapdock indicator.")
                        if(reporting.isNotEmpty()) {
                            HorizontalDivider(Modifier.padding(vertical=8.dp))
                            Text("Available sources",style=MaterialTheme.typography.labelLarge,
                                color=MaterialTheme.colorScheme.primary)
                            for(source in reporting) option(source.key,source.name,"${source.reading?.percent}%")
                        }
                    }
                    if(!selectable && !scanning) Text("The selected source is unavailable. Reconnect it or choose another source.")
                    if(!scanning && sources.any { it.reading==null }) {
                        Text("No battery reading",style=MaterialTheme.typography.labelLarge)
                        Text(sources.filter { it.reading==null }.map { it.name }.distinct().joinToString(" · "),
                            style=MaterialTheme.typography.bodyMedium,color=MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    OutlinedButton(refresh,Modifier.heightIn(min=48.dp),enabled=!scanning) { Text("Check again") }
                }
            }
        },
        confirmButton={
            if(supported) Button({ save(choice) },Modifier.heightIn(min=48.dp),enabled=ready && selectable && !scanning) {
                Text("Save")
            } else Button(dismiss) { Text("Close") }
        },
        dismissButton={ if(supported) TextButton(dismiss,Modifier.heightIn(min=48.dp)) { Text("Cancel") } }
    )
}
