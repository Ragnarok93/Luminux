// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.net.TrafficStats
import android.os.Process
import android.os.SystemClock
import java.io.Closeable
import java.io.File
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel

// Pass only the physical GPU family and model. The Android renderer string
// may include version and build details, and cannot prove guest acceleration.
private val gpuModel=Regex("""(?i)\b(Xclipse|Adreno)[ -]*(?:\(TM\)|™)?[ -]*([0-9]{3,4})\b""")
internal fun monitorModel(renderer:String?):String {
    val match=gpuModel.find(renderer ?: return "unknown") ?: return "unknown"
    val family=if(match.groupValues[1].equals("Adreno",true)) "Adreno" else "Xclipse"
    return family+"_"+match.groupValues[2]
}

// Both directions must come from the same accounting scope. Zero is a
// valid idle counter. An unavailable sample must not reset the guest rate.
internal fun monitorRecord(elapsedMs:Long,renderer:String?,
                           device:()->Pair<Long,Long>,uid:()->Pair<Long,Long>):String {
    fun counters(scope:String,read:()->Pair<Long,Long>):String? {
        val (rx,tx)=runCatching(read).getOrNull() ?: return null
        return if(rx>=0 && tx>=0) "$scope $rx $tx" else null
    }
    val traffic=counters("device",device) ?: counters("uid",uid) ?: "none -1 -1"
    return "v1 $elapsedMs $traffic ${monitorModel(renderer)}\n"
}

// No periodic host polling. The monitor closes a fixed, empty marker in
// its own display directory. Never consume any guest-provided content.
internal class DesktopMonitor(private val directory:File):Closeable {
    private val requests=Channel<Unit>(Channel.CONFLATED)
    private val worker=CoroutineScope(Dispatchers.IO).launch(start=CoroutineStart.LAZY) {
        val renderer=rendererName()
        for(signal in requests) {
            ensureActive()
            val record=monitorRecord(SystemClock.elapsedRealtime(),renderer,
                device={ TrafficStats.getTotalRxBytes() to TrafficStats.getTotalTxBytes() },
                uid={
                    val uid=Process.myUid()
                    TrafficStats.getUidRxBytes(uid) to TrafficStats.getUidTxBytes(uid)
                })
            ensureActive()
            runCatching { publishDesktopStatus(directory,"luminux-monitor",record) }
            delay(200) // Bound work even if a guest floods the observer.
        }
    }

    fun request() {
        if(requests.trySend(Unit).isSuccess) worker.start()
    }

    override fun close() {
        requests.cancel()
        worker.cancel()
    }
}
