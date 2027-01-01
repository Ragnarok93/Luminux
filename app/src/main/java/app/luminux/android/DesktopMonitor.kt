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
private val gpuModels=listOf(
    "Xclipse" to Regex("""(?i)\bXclipse[ -]*([0-9]{3,4})\b"""),
    "Adreno" to Regex("""(?i)\bAdreno[ -]*(?:\(TM\)|™)?[ -]*([0-9]{3,4}L?|X[0-9]-[0-9]{2,3})\b"""),
    "Mali" to Regex("""(?i)\bMali[ -]*([GT]?[0-9]{2,4})\b"""),
    "Immortalis" to Regex("""(?i)\bImmortalis[ -]*(G[0-9]{2,4})\b"""),
    "PowerVR" to Regex("""(?i)\b(?:PowerVR|IMG) *(?:Rogue *)?([A-Z]{1,4}[0-9]{2,5}(?:-[0-9]{2,4})?)\b""")
)
internal fun monitorModel(renderer:String?):String {
    if(renderer==null) return "unknown"
    for((family,pattern) in gpuModels) {
        val match=pattern.find(renderer) ?: continue
        val model=match.groupValues[1].uppercase()
        if(model.all { it in 'A'..'Z' || it in '0'..'9' || it=='-' }) return "${family}_$model"
    }
    return "unknown"
}

private val gpuSensors=GpuSensors()

// Both directions must come from the same accounting scope. Zero is a
// valid idle counter. An unavailable sample must not reset the guest rate.
internal fun monitorRecord(elapsedMs:Long,renderer:String?,
                           device:()->Pair<Long,Long>,uid:()->Pair<Long,Long>,
                           sensors:(Long)->GpuReading=gpuSensors::sample):String {
    fun counters(scope:String,read:()->Pair<Long,Long>):String? {
        val (rx,tx)=runCatching(read).getOrNull() ?: return null
        return if(rx>=0 && tx>=0) "$scope $rx $tx" else null
    }
    val traffic=counters("device",device) ?: counters("uid",uid) ?: "none -1 -1"
    val gpu=runCatching { sensors(elapsedMs) }.getOrNull()
    // Units are %, kHz, milli-degrees Celsius and bytes. A missing field
    // is independent of the other sensors and the network scope.
    return "v2 $elapsedMs $traffic ${monitorModel(renderer)} "+
        "${gpu?.busyPercent ?: -1} ${gpu?.clockKHz ?: -1} ${gpu?.tempMilliC ?: -1} ${gpu?.allocatedBytes ?: -1}\n"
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
