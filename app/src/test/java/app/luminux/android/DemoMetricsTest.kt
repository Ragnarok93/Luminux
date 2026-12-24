// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.*
import org.junit.Test

class DemoMetricsTest {
    private val full=Resolution.FULL_HD.standard
    private val ms=1_000_000L

    @Test fun publishedFramesCoalesceAndDetachedOutputsReceiveNoCallback() {
        val tasks=mutableListOf<Runnable>()
        val wake=FrameWakeups { tasks.add(it) }
        var phone=0
        var monitor=0
        val a:()->Unit={ phone++ }
        val b:()->Unit={ monitor++ }
        wake.published()
        assertTrue(tasks.isEmpty())
        wake.attach(a)
        wake.attach(b)
        repeat(5) { wake.published() }
        assertEquals(1,tasks.size)
        tasks.removeAt(0).run()
        wake.published()
        wake.detach(a)
        tasks.removeAt(0).run()
        assertEquals(1,phone)
        assertEquals(2,monitor)
        wake.detach(b)
        wake.published()
        assertTrue(tasks.isEmpty())
    }

    @Test fun aBlinkingCaretCannotTurnAnAnimationIntoOneFps() {
        val meter=DesktopRate()
        repeat(121) { meter.record(it*18*ms,120) }
        assertEquals("55.6 FPS · 18.0 ms",meter.label(2160*ms))
        meter.record(3153*ms,120)
        assertEquals("Sparse updates",meter.label(3153*ms))
        assertTrue(meter.pacing()!!.startsWith("Recent active intervals · 55.6 FPS"))
        assertTrue(meter.pacing()!!.endsWith("120/120 over 1.5 periods"))
        meter.record(4146*ms,120)
        assertFalse(meter.label(4146*ms).contains("1.0 FPS"))
        meter.record(4154*ms,60)
        assertEquals("Sampling…",meter.label(4154*ms))
        assertNull(meter.pacing())
    }

    @Test fun demoTimingExcludesOldRepliesAndPreexistingDamageWait() {
        val phone=PresentationStats()
        val monitor=PresentationStats()
        phone.submit(1)
        phone.ack(ms,0,"Vulkan")
        val run=DemoMetrics(100*ms,full,120,phone,monitor)
        run.record(110*ms,full,120,ms,5000,1000000,true)
        run.record(130*ms,full,120,2*ms,100,15000,true)
        run.record(150*ms,full,120,4*ms,300,13000,true)
        phone.submit(3,2*ms)
        phone.ack(140*ms,130*ms,"Vulkan")
        val summary=run.summary(1100*ms)
        assertTrue(summary.contains("3 updates in 1.00 s · 3.0 FPS · 950.0 ms longest gap"))
        assertTrue(summary.contains("0.20 ms setup · 14.00 ms wait for frame · 3.00 ms Android transfer"))
        assertTrue(summary.contains("Phone · 1 completed · 1.0/s · 1 skipped"))
        assertTrue(summary.contains("2.00 ms ready to send"))
        assertFalse(summary.contains("Monitor"))
        assertFalse(summary.contains("Mode changed"))
    }

    @Test fun noMotionAndChangingModeAreVisibleInTheResult() {
        fun demo()=DemoMetrics(0,full,120,PresentationStats(),PresentationStats())
        assertTrue(demo().summary(5000*ms).startsWith("0 updates in 5.00 s · 0.0 FPS"))
        val x11=demo()
        x11.record(10*ms,full,120,0,0,0,false)
        x11.record(20*ms,full,60,0,0,0,false)
        val summary=x11.summary(30*ms)
        assertTrue(summary.contains("Mode changed"))
        assertFalse(summary.contains("Wayland"))
    }

    @Test fun exactlyOneCreditPerFrameWithOverlappedCaptureAndNoBursts() {
        val clock=CaptureSchedule()
        assertTrue(clock.requestOnArrival(0L,120))
        assertNull(clock.remainingMillis(3*ms))
        assertFalse(clock.requestOnArrival(5*ms,120))
        assertEquals(1L,clock.remainingMillis(7*ms))
        assertNull(clock.remainingMillis(8*ms))
        assertFalse(clock.requestOnArrival(11*ms,120))
        assertEquals(0L,clock.remainingMillis(19*ms))
        assertTrue(clock.requestOnArrival(800*ms,120))
        assertNull(clock.remainingMillis(803*ms))
        assertTrue(clock.requestOnArrival(807*ms,60))
        assertFalse(clock.requestOnArrival(815*ms,60))
        assertEquals(6L,clock.remainingMillis(817*ms))
    }
}
