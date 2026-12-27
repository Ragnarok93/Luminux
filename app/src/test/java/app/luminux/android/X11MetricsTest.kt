// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.*
import org.junit.Test

class X11MetricsTest {
    private val full=Resolution.FULL_HD.standard
    private val ms=1_000_000L
    private fun demo()=DemoMetrics(0,full,120,PresentationStats(),PresentationStats())
    private fun DemoMetrics.pixel(time:Long,timing:X11Timing?=null) =
        record(time*ms,full,120,0,0,0,false,x11=timing)

    @Test fun firstFrameIsExcludedAndGapsAreMeasuredFromThePriorPixel() {
        val run=demo()
        run.pixel(100,X11Timing(0,80*ms,90*ms))
        run.pixel(110,X11Timing(101*ms,103*ms,106*ms))
        run.pixel(130,X11Timing(112*ms,116*ms,122*ms))
        val text=run.summary(200*ms)
        assertTrue(text,text.contains("X11 avg/p95 (ms) · 2/2 timed"))
        assertTrue(text,text.contains("before request 1.50/2.00 · request to first byte 3.00/4.00"))
        assertTrue(text,text.contains("read/decode 4.50/6.00 · Android publish 6.00/8.00"))
        assertFalse(text.contains("Wayland"))
    }

    @Test fun incompleteOrOutOfOrderClocksKeepTheUpdateButSkipItsSplit() {
        val run=demo()
        run.pixel(10)
        run.pixel(20)
        run.pixel(30,X11Timing(19*ms,21*ms,22*ms))
        run.pixel(40,X11Timing(32*ms,31*ms,33*ms))
        run.pixel(50,X11Timing(41*ms,44*ms,43*ms))
        run.pixel(60,X11Timing(52*ms,55*ms,61*ms))
        run.pixel(70,X11Timing(60*ms,60*ms,65*ms))
        val text=run.summary(80*ms)
        assertTrue(text,text.startsWith("7 updates"))
        assertTrue(text,text.contains("1/6 timed · before request 0.00/0.00"))
        assertTrue(text,text.contains("read/decode 5.00/5.00 · Android publish 5.00/5.00"))
    }

    @Test fun p95UsesIndependentStageSamplesAndRetainsFractionalMilliseconds() {
        val run=demo()
        run.pixel(0)
        repeat(20) { i ->
            val start=i*10*ms
            val firstByte=start+if(i==19) 9*ms else ms/4
            run.pixel((i+1)*10L,X11Timing(start,firstByte,firstByte+ms))
        }
        val text=run.summary(200*ms)
        assertTrue(text,text.contains("request to first byte 0.69/0.25"))
        assertTrue(text,text.contains("read/decode 1.00/1.00 · Android publish 8.31/8.75"))
    }

    @Test fun noSplitIfTimingIsMissingOrTheSessionUsesWayland() {
        val run=demo()
        run.pixel(10)
        run.pixel(20)
        assertFalse(run.summary(30*ms).contains("X11"))
        val wayland=demo()
        wayland.record(ms,full,120,ms,100,200,true)
        wayland.record(10*ms,full,120,ms,100,200,true,x11=X11Timing(ms,5*ms,9*ms))
        val text=wayland.summary(10*ms)
        assertFalse(text.contains("X11"))
        assertTrue(text,text.contains("Wayland averages · 0.10 ms setup · 0.20 ms wait for frame · 1.00 ms Android transfer"))
    }
}
