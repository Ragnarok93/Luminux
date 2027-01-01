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
            { 0L to 6000000000L },{ uidReads++; 4L to 5L })
        assertEquals("v1 7491 device 0 6000000000 Xclipse_940\n",sample)
        assertEquals(0,uidReads)
    }

    @Test fun unavailableDirectionOrDeniedReadFallsBackAsAPair() {
        for(device in listOf<()->Pair<Long,Long>>(
            { -1L to 99L },{ 100L to -1L },{ throw SecurityException() })) {
            assertEquals("v1 42 uid 8 0 Adreno_650\n",
                monitorRecord(42L,"Adreno (TM) 650",device,{ 8L to 0L }))
            assertEquals("v1 42 none -1 -1 unknown\n",
                monitorRecord(42L,null,device,{ throw IllegalStateException() }))
            assertEquals("v1 42 none -1 -1 unknown\n",
                monitorRecord(42L,"llvmpipe",device,{ -1L to 0L }))
        }
    }

    @Test fun modelOnlyAllowsKnownFamiliesAndAsciiNumbers() {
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
        val record=monitorRecord(123L,null,{ 1000L to 2000L },{ -1L to -1L })
        publishDesktopStatus(dir,status.name,record)
        assertFalse(Files.isSymbolicLink(status.toPath()))
        assertEquals("unchanged",target.readText())
        assertEquals(record,status.readText())
        assertEquals(listOf(status.name),dir.list()!!.toList())
    }
}
