// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.*
import org.junit.Test

class DisplayGpuTest {
    @Test fun queryOnlyOpenableDevicesAndPreferAmdOverUnknownOrOtherDrivers() {
        for(first in listOf(false,null)) {
            val queries=mutableListOf<RenderNode>()
            val selected=guestDevice(true,Family.XCLIPSE,{ node ->
                queries.add(node)
                if(node==RenderNode.FIRST) first else true
            }) { true }
            assertEquals(RenderNode.SECOND,selected)
            assertEquals(listOf(RenderNode.FIRST,RenderNode.SECOND),queries)
        }
        assertNull(guestDevice(true,Family.XCLIPSE,{ false }) { true })
        assertNull(guestDevice(true,Family.XCLIPSE,{ error("denied node") }) { false })
        assertNull(guestDevice(false,null,{ error("opted out") }) { error("opted out") })
        assertEquals(RenderNode.KGSL,guestDevice(true,Family.ADRENO,{ error("KGSL") }) { true })
        assertEquals(RenderNode.FIRST,guestDevice(true,Family.XCLIPSE,{ null }) { true })
    }

    private class Release(val dueMs:Int):AutoCloseable {
        var closed=false
        override fun close() {
            check(!closed)
            closed=true
        }
    }

    @Test fun mirroredDelayedReleaseRemainsPendingUntilBothScreensHaveFinished() {
        var available=0
        val slot=FrameLease<Release> { available++ }
        val phone=Release(8)
        val monitor=Release(150)
        assertTrue(slot.tryAcquire { false })
        slot.retain()
        slot.retain()
        slot.release(phone)
        slot.release()
        assertEquals(0,available)
        slot.release(monitor)
        assertEquals(1,available)
        for(elapsed in listOf(0,8,100,149)) {
            assertFalse(slot.tryAcquire { it.dueMs<=elapsed })
            assertFalse(phone.closed)
            assertFalse(monitor.closed)
        }
        assertTrue(slot.tryAcquire { it.dueMs<=150 })
        assertTrue(phone.closed)
        assertTrue(monitor.closed)
        slot.release()
        assertEquals(2,available)
    }

    @Test fun disconnectWhileWaitingClosesPendingFencesWithoutRecyclingTheSlot() {
        val slot=FrameLease<Release> {}
        val monitor=Release(150)
        assertTrue(slot.tryAcquire { false })
        slot.release(monitor)
        assertFalse(slot.tryAcquire { false })
        slot.retire()
        assertTrue(monitor.closed)
        assertThrows(IllegalStateException::class.java) { slot.tryAcquire { true } }
    }
}
