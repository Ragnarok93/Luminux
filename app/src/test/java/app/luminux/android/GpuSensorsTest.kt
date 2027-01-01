// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class GpuSensorsTest {
    @get:Rule val sys=TemporaryFolder()
    private fun node(name:String,value:String)=sys.root.resolve(name).apply {
        parentFile!!.mkdirs()
        writeText(value)
    }

    @Test fun deviceReadingsSurvivePartialFailureAndZeroIsIdle() {
        val dir="kernel/gpu"
        val load=node("$dir/gpu_busy","0\n")
        val clock=node("$dir/gpu_clock","1095000\n")
        node("$dir/gpu_tmu","42.5  \n")
        val reader=GpuSensors(sys.root)
        assertEquals(GpuReading(0,1095000,42005),reader.sample(500))
        load.writeText("101")
        clock.writeText("0")
        assertEquals(GpuReading(null,0,42005),reader.sample(1000))
        clock.delete()
        load.writeText("54 %")
        assertEquals(GpuReading(54,null,42005),reader.sample(1500))
    }

    @Test fun kgslDifferencesBusyAndTotalOnceAcrossReaders() {
        val path="class/kgsl/kgsl-3d0"
        val counters=node("$path/gpubusy","200 500")
        node("$path/gpuclk","587000000")
        node("class/kgsl/kgsl/page_alloc","8000000000")
        val reader=GpuSensors(sys.root)
        assertEquals(GpuReading(null,587000,null,8000000000),reader.sample(500))
        counters.writeText("250 700")
        assertNull(reader.sample(550).busyPercent)
        assertEquals(25,reader.sample(1000).busyPercent)
        counters.writeText("0 50")
        assertNull(reader.sample(1500).busyPercent)
        counters.writeText("0 250")
        assertEquals(0,reader.sample(2000).busyPercent)
        counters.writeText("2000 8000")
        assertNull(reader.sample(10000).busyPercent)
    }

    @Test fun frozenKgslIsNotEvidenceOfClearOnRead() {
        val pair=node("class/kgsl/kgsl-3d0/gpubusy","40 100")
        val reader=GpuSensors(sys.root)
        for(i in 0L..5L) assertNull(reader.sample(i*500).busyPercent)
        pair.writeText("40 200")
        assertEquals(0,reader.sample(3000).busyPercent)
    }

    @Test fun detectsClearOnReadKgslAndTriesPercentageDuringWarmup() {
        val path="class/kgsl/kgsl-3d0"
        val counters=node("$path/gpubusy","400 1000")
        node("$path/gpu_busy_percentage","15%")
        node("$path/clock_mhz","635")
        node("$path/temp","425")
        val reader=GpuSensors(sys.root)
        assertEquals(GpuReading(15,635000,42500),reader.sample(500))
        for(t in 2L..3L) {
            counters.writeText("${400/t} 1000")
            assertEquals(15,reader.sample(t*500).busyPercent)
        }
        counters.writeText("670 1000")
        assertEquals(67,reader.sample(2000).busyPercent)
    }

    @Test fun maliRequiresElapsedTimeAndDoesNotUseModelOrOtherNodeAsBaseline() {
        val info=node("class/misc/mali0/device/gpuinfo","Mali-G57 MC2\n")
        val other=node("devices/platform/1c500000.mali/gpuinfo","Mali-G57 MC2\n")
        val reader=GpuSensors(sys.root)
        assertNull(reader.sample(0).busyPercent)
        info.writeText("Mali-G57 MC2\nbusy 30000\n")
        assertNull(reader.sample(1000).busyPercent)
        info.writeText("Mali-G57 MC2\nbusy 30250\n")
        assertEquals(25,reader.sample(2000).busyPercent)
        info.writeText("Mali-G57 MC2\nbusy 2\n")
        assertNull(reader.sample(3000).busyPercent)
        info.delete()
        other.writeText("Mali-G57 MC2\nbusy 1000")
        assertNull(reader.sample(4000).busyPercent)
        other.writeText("Mali-G57 MC2\nbusy 1670")
        assertEquals(67,reader.sample(5000).busyPercent)
    }

    @Test fun rejectsInterconnectCpuAndSkinAndRediscoversLateSensors() {
        for(name in listOf("soc:qcom,gpubw","mali-bus","gpu-bw","gpu_llcc","kgsl-ddr","cpu")) {
            node("class/devfreq/$name/load","99")
            node("class/devfreq/$name/cur_freq","950000000")
        }
        for((index,name) in listOf("battery","gpu-ocp","gpu-skin","pmic-g3d","cpu-0").withIndex()) {
            node("class/thermal/thermal_zone$index/type",name)
            node("class/thermal/thermal_zone$index/temp","91000")
        }
        val reader=GpuSensors(sys.root)
        assertEquals(GpuReading(),reader.sample(0))
        node("devices/virtual/devfreq/soc-13000000.panfrost/load","21@614400000Hz")
        node("devices/virtual/devfreq/soc-13000000.panfrost/cur_freq","614400000")
        node("devices/virtual/thermal/thermal_zone11/type","G3D\n")
        node("devices/virtual/thermal/thermal_zone11/temp","51025")
        assertEquals(GpuReading(21,614400,51025),reader.sample(61000))
    }

    @Test fun readableVendorAlternativesAndBadValues() {
        val ged=node("kernel/ged/hal/gpu_utilization","45 12 43")
        val pvr=node("class/pvr/gpu_utilisation","38%")
        val drm=node("class/drm/card0/device/gpu_busy_percent","50")
        val anonymous=node("class/devfreq/012345/gpu_busy_percentage","27")
        node("class/thermal/thermal_zone1/type","gpu-silicon")
        node("class/thermal/thermal_zone1/temp","38")
        val reader=GpuSensors(sys.root)
        assertEquals(GpuReading(45,tempMilliC=38000),reader.sample(0))
        ged.delete()
        assertEquals(38,reader.sample(500).busyPercent)
        pvr.delete()
        assertEquals(50,reader.sample(1000).busyPercent)
        drm.delete()
        assertEquals(27,reader.sample(1500).busyPercent)
        for((i,bad) in listOf("-1","614400000","101%","N/A","Mali G57","0".repeat(2048)).withIndex()) {
            anonymous.writeText(bad)
            assertNull(reader.sample(2000L+500L*i).busyPercent)
        }
    }
}
