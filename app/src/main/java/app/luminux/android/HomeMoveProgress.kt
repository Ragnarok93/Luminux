// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.text.format.Formatter
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

@Composable
internal fun HomeMoveProgress(item:Installed,control:HomeMoveControl) {
    val context=LocalContext.current
    val status by produceState(control.snapshot(),control) {
        while(true) {
            value=control.snapshot()
            delay(250)
        }
    }
    val p=status
    fun size(bytes:Long)=Formatter.formatShortFileSize(context,bytes)
    val label=when(p.stage) {
        MoveStage.SCAN,MoveStage.COPY,MoveStage.VERIFY -> when {
            p.step==MoveStep.COPY && p.staged -> "Preparing the encrypted copy"
            p.step==MoveStep.COPY && (p.verifiedEntries>0 || p.verified>0) -> "Copying and verifying"
            else -> p.step.label
        }
        MoveStage.CANCELLING -> if(p.timedOut) "Stopping stalled move" else "Cancelling safely"
        MoveStage.COMMIT -> "Switching Home"
        MoveStage.CLEANUP -> "Finishing cleanup"
    }
    Column(Modifier.fillMaxWidth(),verticalArrangement=Arrangement.spacedBy(10.dp)) {
        Text(item.name,style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
        Row(verticalAlignment=Alignment.CenterVertically,horizontalArrangement=Arrangement.spacedBy(12.dp)) {
            Text(label,Modifier.weight(1f),style=MaterialTheme.typography.titleMedium,fontWeight=FontWeight.SemiBold)
            if(p.stage!=MoveStage.SCAN && p.entries>0)
                Text("${(p.fraction*100).toInt()}%",style=MaterialTheme.typography.titleMedium,color=colors.primary)
        }
        if(p.stage==MoveStage.SCAN) {
            Text("${p.entries} items found · "+size(p.total))
        } else if(p.entries>0) {
            LinearProgressIndicator(progress={p.fraction},modifier=Modifier.fillMaxWidth())
            val drive=if(p.volumeBytes>0) "Written to drive "+size(p.written)+" of "+size(p.volumeBytes)+"\n" else ""
            Text("Copied "+size(p.copied)+" of "+size(p.total)+" · ${p.copiedEntries} of ${p.entries} items\n"+
                drive+"Verified "+size(p.verified)+" of "+size(p.total)+" · ${p.verifiedEntries} of ${p.entries} items",
                style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
        }
        Text(when {
            p.stage==MoveStage.CANCELLING -> "Keep the drive connected. Pending operations must finish before cleanup."
            !p.canCancel -> "Keep the drive connected until cleanup finishes."
            p.step==MoveStep.WAIT -> "The move will start when the current file transfer finishes."
            p.idleSeconds>=10 -> "No progress for ${p.idleSeconds} s. Luminux will request cancellation at $HOME_IDLE_SECONDS seconds."
            else -> "Keep the drive connected. You can cancel until the new Home is verified."
        },style=MaterialTheme.typography.bodyMedium)
        if(p.canCancel) OutlinedButton(onClick={ control.cancel() },
            modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) { Text("Cancel move") }
    }
}

@Composable
internal fun HomeMoveDialog(item:Installed,control:HomeMoveControl,dismiss:()->Unit) {
    AlertDialog(onDismissRequest=dismiss,title={Text("Moving Home")},
        text={Column(Modifier.verticalScroll(rememberScrollState())) { HomeMoveProgress(item,control) }},
        confirmButton={TextButton(dismiss) { Text("Return to desktops") }})
}

@Composable
internal fun HomeMoveNotice() {
    val notice=Homes.notices.values.firstOrNull() ?: return
    fun close() { Homes.notices.remove(notice.item.folder) }
    AlertDialog(onDismissRequest=::close,title={Text(notice.title)},
        text={Text(notice.item.name+"\n\n"+notice.detail,Modifier.verticalScroll(rememberScrollState()))},
        confirmButton={TextButton(::close) { Text("Done") }})
}
