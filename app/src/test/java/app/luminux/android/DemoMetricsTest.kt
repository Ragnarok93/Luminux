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
        assertTrue(summary.contains("3 updates in 1.00 s · 3.0 FPS"))
        assertTrue(summary.contains("0.20 ms setup · 14.00 ms wait for frame · 3.00 ms Android transfer"))
        assertTrue(summary.contains("Phone · 1 completed · 1.0/s · 1 superseded before submit"))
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

    @Test fun commitTimingExcludesOldAndUnavailableSamplesAndSeparatesPaths() {
        val run=DemoMetrics(0,full,120,PresentationStats(),PresentationStats())
        var now=0L
        fun record(path:WaylandCapturePath,wait:Int,after:Int) {
            now+=20*ms
            run.record(now,full,120,ms,500,wait,true,80,path,after)
        }
        record(WaylandCapturePath.WLR_SHM,1_000_000,500_000)
        record(WaylandCapturePath.EXT_DMABUF,8000,1000)
        record(WaylandCapturePath.EXT_DMABUF,14000,3000)
        record(WaylandCapturePath.EXT_DMABUF,19000,-1)
        record(WaylandCapturePath.EXT_FALLBACK,12000,8500)
        record(WaylandCapturePath.WLR_FALLBACK,18000,-1)
        val report=run.summary(now)
        assertFalse(report.contains("wlr screencopy · Shared memory · 1/1"))
        assertTrue(report.contains("DMA-BUF to shared memory · Damage tiles · 2/3 timed"))
        assertTrue(report.contains("9.00 ms request to commit · 2.00 ms commit to ready"))
        assertTrue(report.contains("guest tile copy"))
        assertTrue(report.contains("Shared memory after DMA-BUF failure · 1/1 timed"))
        assertTrue(report.contains("3.50 ms request to commit · 8.50 ms commit to ready"))
        assertTrue(report.contains("Shared memory after ext failure · 0/1 timed"))
        assertEquals(2,report.lines().count { it.startsWith("Frame wait averages") })
    }

    @Test fun wholeDemoReportsJitterIncludingStallsSeparatelyFromIdleBoundaries() {
        val run=DemoMetrics(0,full,120,PresentationStats(),PresentationStats())
        run.record(ms,full,120,ms,100,999999,true,500000)
        var now=ms
        repeat(100) { i ->
            now+=when {
                i==99 -> 200*ms
                i>=94 -> 14*ms
                else -> 8*ms
            }
            run.record(now,full,120,ms,200,(i+1)*1000,true,(i+1)*10)
        }
        val text=run.summary(now+300*ms)
        assertTrue(text,text.contains("1.00 ms to first update · 300.00 ms after last update"))
        assertFalse(text.contains("longest gap"))
        assertTrue(text,text.contains("8.00 ms median · 14.00 ms p95 · 14.00 ms p99 · 200.00 ms max"))
        assertTrue(text,text.contains("6/100 over 1.5 periods"))
        assertTrue(text,text.contains("0.95 ms p95 · 95.00 ms frame wait p95"))
    }

    @Test fun aChangedRefreshTargetSuppressesTheFixedBudgetComparison() {
        val run=DemoMetrics(0,full,120,PresentationStats(),PresentationStats())
        run.record(ms,full,120,ms,0,0,true)
        run.record(15*ms,full,60,ms,0,0,true)
        val text=run.summary(20*ms)
        assertTrue(text.contains("Mode changed"))
        assertFalse(text.contains("over 1.5 periods"))
    }
}
