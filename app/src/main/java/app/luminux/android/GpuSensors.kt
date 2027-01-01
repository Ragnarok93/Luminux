// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.io.File
import kotlin.math.roundToInt

internal data class GpuReading(
    val busyPercent:Int?=null,
    val clockKHz:Long?=null,
    val tempMilliC:Int?=null,
    val allocatedBytes:Long?=null
)

// Read only known attributes under Android's sysfs, on the monitor's I/O
// worker. There is no guest-selected path, root shell or driver dependency.
internal class GpuSensors(private val sys:File=File("/sys")) {
    private val usage=linkedSetOf<File>()
    private val clocks=linkedSetOf<File>()
    private val temperatures=linkedSetOf<File>()
    private val allocated=sys.resolve("class/kgsl/kgsl/page_alloc")
    private val intervals=mutableMapOf<File,Interval>()
    private var discoveredAt:Long?=null
    private var sampledAt:Long?=null
    private var latest=GpuReading()

    private fun File.contents():String? = try {
        inputStream().use { stream ->
            val data=ByteArray(1024)
            val n=stream.read(data)
            if(n in 1 until data.size) String(data,0,n,Charsets.US_ASCII).trimEnd() else null
        }
    } catch(_:java.io.IOException) { null }
      catch(_:SecurityException) { null }

    private fun discover() {
        usage.clear()
        clocks.clear()
        temperatures.clear()
        fun candidates(group:MutableSet<File>,dir:File,vararg names:String) {
            for(name in names) {
                val file=dir.resolve(name)
                if(file.canRead()) group.add(file)
            }
        }
        val kgsl=sys.resolve("class/kgsl/kgsl-3d0")
        candidates(usage,kgsl,"gpubusy","gpu_busy_percentage","devfreq/gpu_load","gpuload")
        candidates(clocks,kgsl,"clock_mhz","gpuclk","gpu_clock","devfreq/cur_freq")
        candidates(temperatures,kgsl,"temp","devfreq/temp")
        candidates(usage,sys,"kernel/gpu/gpu_busy","devices/platform/gpusysfs/gpu_busy",
            "class/misc/mali0/device/utilisation","class/misc/mali0/device/utilization",
            "class/misc/mali0/device/gpuinfo","devices/platform/mali/utilization",
            "kernel/ged/hal/gpu_utilization","module/ged/parameters/gpu_loading",
            "class/misc/pvrsrvkm/device/utilisation","class/pvr/utilisation",
            "class/pvr/gpu_utilisation","class/drm/card0/device/gpu_busy_percent","class/devfreq/gpu/load")
        candidates(clocks,sys,"kernel/gpu/gpu_clock","class/misc/mali0/device/cur_freq",
            "class/devfreq/gpu/cur_freq","class/devfreq/kgsl-3d0/cur_freq")
        candidates(temperatures,sys,"kernel/gpu/gpu_tmu","kernel/gpu/temp","class/misc/mali0/device/temp")

        // Some builds permit directly opening a known file but not listing
        // its parent. Keep direct probes above, then try vendor-specific names.
        for(root in listOf("class/devfreq","devices/virtual/devfreq","devices/platform")) {
            for(node in sys.resolve(root).listFiles().orEmpty().sortedBy { it.name }) {
                val name=node.name.lowercase()
                if(bus.containsMatchIn(name)) continue
                val gpu=gpuNode.containsMatchIn(name)
                if(!gpu && root=="devices/platform") continue
                candidates(usage,node,"gpu_busy_percentage","gpu_busy_percent","gpuinfo")
                if(!gpu) continue
                candidates(usage,node,"gpu_load","utilisation","utilization","load","gpu_busy")
                candidates(clocks,node,"cur_freq","gpu_clock")
            }
        }
        for(root in listOf("class/thermal","devices/virtual/thermal")) {
            val zones=sys.resolve(root).listFiles().orEmpty()
                .filter { it.name.startsWith("thermal_zone") }
                .mapNotNull { zone ->
                    val type=zone.resolve("type").contents()?.lowercase() ?: return@mapNotNull null
                    if(!gpuNode.containsMatchIn(type) || nonDie.containsMatchIn(type)) null
                    else zone to if("gpu-silicon" in type) 0 else 1
                }
            for((zone,_) in zones.sortedBy { it.second }) candidates(temperatures,zone,"temp")
        }
        intervals.keys.retainAll(usage)
    }

    // Several sessions can sample one GPU. Share a single reader because
    // some KGSL kernels clear the busy/total pair on every read.
    @Synchronized
    fun sample(now:Long):GpuReading {
        val gap=sampledAt?.let { now-it }
        if(gap!=null && gap in 0L until 400L) return latest
        if(gap==null || gap<0 || gap>6000) intervals.clear()
        if(discoveredAt?.let { now-it in 0L until 60000L }!=true) {
            discover()
            discoveredAt=now
        }
        val busy=usage.firstNotNullOfOrNull { file ->
            val text=file.contents() ?: return@firstNotNullOfOrNull null
            when(file.name) {
                "gpubusy" -> {
                    val pair=text.trim().split(space)
                    val active=pair.firstOrNull()?.toLongOrNull()
                    val total=pair.getOrNull(1)?.toLongOrNull()
                    if(active==null || total==null || total<=0 || active !in 0..total) null
                    else intervals.getOrPut(file) { Interval() }.read(active,total,now,true)
                }
                "gpuinfo" -> {
                    // A model name alone (often ending in a core count) is not a counter.
                    val ms=text.lineSequence().elementAtOrNull(1)?.trim()?.split(space)?.lastOrNull()?.toLongOrNull()
                    if(ms==null || ms<0) null
                    else intervals.getOrPut(file) { Interval() }.read(ms,now,now,false)
                }
                else -> percent.matchEntire(text.trim())?.groupValues?.get(1)?.toDoubleOrNull()
                    ?.takeIf { it in 0.0..100.0 }?.toInt()
            }
        }
        latest=GpuReading(busy,clocks.firstNotNullOfOrNull { clock(it) },
            temperatures.firstNotNullOfOrNull { temperature(it) },
            if(allocated.canRead()) allocated.contents()?.trim()?.toLongOrNull()?.takeIf { it in 0..(1L shl 40) } else null)
        sampledAt=now
        return latest
    }

    private class Interval {
        private var previousTime:Long?=null
        private var previousActive=0L
        private var previousTotal=0L
        private var resets=0
        private var perRead=false

        fun read(active:Long,total:Long,now:Long,kgsl:Boolean):Int? {
            val gap=previousTime?.let { now-it }
            val delta=active-previousActive
            val duration=total-previousTotal
            previousTime=now
            previousActive=active
            previousTotal=total
            if(gap==null || gap !in 1L..6000L) {
                resets=0
                return null
            }
            if(perRead) return ratio(active,total)
            // A suspended cumulative counter can repeat the same pair
            // indefinitely. That does not establish reset-on-read behavior.
            if(kgsl && delta==0L && duration==0L) {
                resets=0
                return null
            }
            if(delta<0 || duration<=0 || (kgsl && delta>duration)) {
                // A single reset rebaselines. Repeated nonmonotonic pairs
                // indicate KGSL's interval format. Mali never uses that format.
                if(kgsl && ++resets>=2) perRead=true
                return null
            }
            resets=0
            return ratio(delta,duration)
        }

        private fun ratio(active:Long,total:Long)=(100.0*active/total).coerceIn(0.0,100.0).roundToInt()
    }

    private fun clock(file:File):Long? {
        val raw=file.contents()?.trim()?.toLongOrNull() ?: return null
        if(raw !in 0L..5_000_000_000L) return null
        val khz=when {
            file.name=="clock_mhz" -> raw*1000
            file.name=="gpuclk" || raw>=10_000_000 -> raw/1000
            raw>=10_000 -> raw
            else -> raw*1000
        }
        return khz.takeIf { it<=5_000_000 }
    }

    private fun temperature(file:File):Int? {
        val text=file.contents()?.trim() ?: return null
        val milli=if(file.name=="gpu_tmu") {
            // SGPU left-aligns the millidegree remainder, e.g. 42.5 means 42005.
            val parts=tmu.matchEntire(text)?.groupValues ?: return null
            parts[1].toInt()*1000+(parts[2].toIntOrNull() ?: 0)
        } else {
            when(val value=text.toIntOrNull() ?: return null) {
                in 1..150 -> value*1000
                in 151..1500 -> value*100
                else -> value
            }
        }
        return milli.takeIf { it in 1..150_000 }
    }

    private companion object {
        val gpuNode=Regex("gpu|g3d|mali|kgsl|panfrost|pvr|powervr|xclipse|adreno")
        val bus=Regex("gpu[-_]?bw|bus|bwmon|llcc|ddr|interconnect|bandwidth")
        val nonDie=Regex("ocp|vdroop|soft_|bcl|socd|batt|usb|skin|quiet|neutral|disp|modem|charger|pa-|ntc|pm8|pmic")
        val space=Regex("""\s+""")
        val percent=Regex("""(?:[\w -]+[:=]\s*)?([0-9]+(?:\.[0-9]+)?)(?:\s*%|@[0-9]+(?:Hz)?|(?:\s+[0-9]+){1,2})?""",RegexOption.IGNORE_CASE)
        val tmu=Regex("""([0-9]{1,3})(?:\.([0-9]{1,3}))?""")
    }
}
