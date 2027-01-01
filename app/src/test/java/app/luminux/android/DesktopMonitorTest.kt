// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class DesktopMonitorTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun reportsDeviceCountersWithoutQueryingUidOrPassingThroughDriverDetails() {
        var uidReads=0
        val sample=monitorRecord(7491L,"Samsung Xclipse 940 (build abc)\nignored",
            { 0L to 6000000000L },{ uidReads++; 4L to 5L }) { GpuReading(0,1095000,42005,1073741824) }
        assertEquals("v2 7491 device 0 6000000000 Xclipse_940 0 1095000 42005 1073741824\n",sample)
        assertEquals(0,uidReads)
    }

    @Test fun unavailableDirectionOrDeniedReadFallsBackAsAPair() {
        for(device in listOf<()->Pair<Long,Long>>(
            { -1L to 99L },{ 100L to -1L },{ throw SecurityException() })) {
            assertEquals("v2 42 uid 8 0 Adreno_650 -1 -1 -1 -1\n",
                monitorRecord(42L,"Adreno (TM) 650",device,{ 8L to 0L }) { throw SecurityException() })
            assertEquals("v2 42 none -1 -1 unknown -1 -1 -1 -1\n",
                monitorRecord(42L,null,device,{ throw IllegalStateException() }) { GpuReading() })
            assertEquals("v2 42 none -1 -1 unknown -1 -1 -1 -1\n",
                monitorRecord(42L,"llvmpipe",device,{ -1L to 0L }) { GpuReading() })
        }
    }

    @Test fun measurementsAreIndependentOfTrafficAndModelDetection() {
        assertEquals("v2 500 none -1 -1 unknown 63 -1 37000 -1\n",
            monitorRecord(500,null,{ -1L to -1L },{ -1L to -1L }) { GpuReading(63,tempMilliC=37000) })
    }

    @Test fun modelOnlyAllowsKnownFamiliesAndAsciiModelNumbers() {
        assertEquals("Mali_G78",monitorModel("Mali-G78 MC24 r42p0"))
        assertEquals("Immortalis_G715",monitorModel("ARM Immortalis-G715"))
        assertEquals("PowerVR_GE8320",monitorModel("PowerVR Rogue GE8320 (device details)"))
        assertEquals("Adreno_X1-85",monitorModel("Qualcomm Adreno (TM) X1-85"))
        assertEquals("Adreno_650",monitorModel("ANGLE (Qualcomm, Adreno™ 650, OpenGL ES)"))
        assertEquals("Xclipse_940",monitorModel("xclipse-940"))
        for(renderer in listOf(null,"NotAdreno 650","Xclipse 9401234","Adreno\n650","Adreno ６５０"))
            assertEquals("unknown",monitorModel(renderer))
    }

    @Test fun publishReplacesGuestLinkAndLeavesTargetIntact() {
        val dir=temp.newFolder()
        val target=temp.newFile().apply { writeText("unchanged") }
        val status=dir.resolve("luminux-monitor")
        Files.createSymbolicLink(status.toPath(),target.toPath())
        val record=monitorRecord(123L,null,{ 1000L to 2000L },{ -1L to -1L }) { GpuReading() }
        publishDesktopStatus(dir,status.name,record)
        assertFalse(Files.isSymbolicLink(status.toPath()))
        assertEquals("unchanged",target.readText())
        assertEquals(record,status.readText())
        assertEquals(listOf(status.name),dir.list()!!.toList())
    }
}
