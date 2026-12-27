// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class X11PacingTest {
    private val ms=1_000_000L

    @Test fun alreadyDecodedFramesUseOnlyTheRemainingBudget() {
        val clock=RequestClock()
        assertEquals(0L,clock.x11WaitNanos(0,120,true))
        assertEquals(333_333L,clock.x11WaitNanos(8*ms,120,true))
        // A delayed server reply must go straight through. The following
        // early reply still follows the original deadline.
        assertEquals(0L,clock.x11WaitNanos(18*ms,120,true))
        assertEquals(1_999_999L,clock.x11WaitNanos(23*ms,120,true))
    }

    @Test fun cursorAndEmptyRepliesNeverAdvanceThePixelClock() {
        val clock=RequestClock()
        assertEquals(0L,clock.x11WaitNanos(0,60,false))
        assertEquals(0L,clock.x11WaitNanos(ms,120,true))
        for(t in 2..6) assertEquals(0L,clock.x11WaitNanos(t*ms,120,false))
        assertEquals(2_333_333L,clock.x11WaitNanos(7*ms,120,true))
    }

    @Test fun wholeMillisecondServerTicksCannotOutrunTheSelectedAverageRate() {
        for(hz in listOf(60,90,120,144,240)) {
            val clock=RequestClock()
            val tick=(1000/hz)*ms
            val period=1_000_000_000L/hz
            var published=0L
            assertEquals(0L,clock.x11WaitNanos(0,hz,true))
            repeat(hz*10) {
                // The next reply is decoded before the next deadline.
                val ready=published+tick
                val hold=clock.x11WaitNanos(ready,hz,true)
                assertEquals(period-tick,hold)
                published=ready+hold
            }
            assertTrue("Rate drift at $hz Hz",published in 9_999_997_600L..10_000_000_000L)
        }
    }

    @Test fun idleAndRefreshChangesResetTheDeadlineWithoutARequestBurst() {
        val clock=RequestClock()
        val idle=5_000*ms
        assertEquals(0L,clock.x11WaitNanos(0,120,true))
        assertEquals(0L,clock.x11WaitNanos(idle,120,true))
        assertEquals(7_333_333L,clock.x11WaitNanos(idle+ms,120,true))
        assertEquals(0L,clock.x11WaitNanos(idle+9*ms,60,true))
        assertEquals(14_666_666L,clock.x11WaitNanos(idle+11*ms,60,true))
        assertEquals(0L,clock.x11WaitNanos(idle+26*ms,90,true))
        assertEquals(111_111L,clock.x11WaitNanos(idle+37*ms,90,true))
    }

    @Test fun fractionalDeadlineDoesNotReturnEarlyAndLongWaitIsCancellable() = runBlocking {
        val deadline=System.nanoTime()+500_000L
        assertTrue(awaitX11Deadline(deadline)>=deadline)
        var published=false
        val worker=launch(start=CoroutineStart.UNDISPATCHED) {
            awaitX11Deadline(System.nanoTime()+1_000*ms)
            published=true
        }
        worker.cancelAndJoin()
        assertFalse(published)
    }
}
