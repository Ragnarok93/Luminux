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
        assertTrue(text,text.contains("read/decode 4.50/6.00 · pacing 0.00/0.00 · Android publish 6.00/8.00 · 0/2 paced"))
        assertFalse(text.contains("payload read"))
        assertFalse(text.contains("Wayland"))
    }

    @Test fun pacingCountsEarlyFramesAndKeepsTheFullInterval() {
        val run=demo()
        run.pixel(10,X11Timing(0,ms,2*ms,publishStartNs=9*ms))
        run.pixel(20,X11Timing(11*ms,13*ms,15*ms,publishStartNs=19*ms))
        run.pixel(30,X11Timing(21*ms,23*ms,27*ms,publishStartNs=27*ms))
        val text=run.summary(30*ms)
        assertTrue(text,text.contains("10.00 ms median · 10.00 ms p95"))
        assertTrue(text,text.contains("before request 1.00/1.00 · request to first byte 2.00/2.00"))
        assertTrue(text,text.contains("read/decode 3.00/4.00 · pacing 2.00/4.00 · Android publish 2.00/3.00 · 1/2 paced"))
    }

    @Test fun invalidPublishTimesSkipOnlyTheAffectedSplits() {
        val run=demo()
        run.pixel(0)
        run.pixel(10,X11Timing(ms,2*ms,5*ms,publishStartNs=4*ms))
        run.pixel(20,X11Timing(11*ms,12*ms,15*ms,publishStartNs=21*ms))
        run.pixel(30,X11Timing(21*ms,22*ms,25*ms,publishStartNs=30*ms))
        val text=run.summary(30*ms)
        assertTrue(text,text.startsWith("4 updates"))
        assertTrue(text,text.contains("1/3 timed"))
        assertTrue(text,text.contains("pacing 5.00/5.00 · Android publish 0.00/0.00 · 1/1 paced"))
    }

    @Test fun rawPayloadIsMeasuredPerUpdateWithinReadDecode() {
        val run=demo()
        run.pixel(10,X11Timing(0,ms,9*ms,8192,8,5*ms,3*ms))
        run.pixel(20,X11Timing(11*ms,12*ms,18*ms,1024,1,3*ms,2*ms))
        run.pixel(30,X11Timing(21*ms,22*ms,28*ms,3072,3,4*ms,ms))
        val text=run.summary(30*ms)
        assertTrue(text,text.contains("read/decode 6.00/6.00 · pacing 0.00/0.00 · Android publish 2.00/2.00"))
        assertTrue(text,text.contains("Within X11 read/decode · 2/2 timed · 2.0 KiB/update · 2.0 raw rectangles/update"))
        assertTrue(text,text.contains("payload read 3.50/4.00 · unpack 1.50/2.00"))
    }

    @Test fun missingOrInvalidPayloadDoesNotDiscardTheOuterTiming() {
        val run=demo()
        run.pixel(0)
        run.pixel(10,X11Timing(ms,2*ms,8*ms))
        run.pixel(20,X11Timing(11*ms,12*ms,18*ms,1024,1,5*ms,2*ms))
        run.pixel(30,X11Timing(21*ms,22*ms,28*ms,1024,1,-ms,2*ms))
        run.pixel(40,X11Timing(31*ms,32*ms,38*ms,512,2,4*ms,2*ms))
        val text=run.summary(40*ms)
        assertTrue(text,text.contains("X11 avg/p95 (ms) · 4/4 timed"))
        assertTrue(text,text.contains("Within X11 read/decode · 1/4 timed · 0.5 KiB/update · 2.0 raw rectangles/update"))
        assertTrue(text,text.contains("payload read 4.00/4.00 · unpack 2.00/2.00"))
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
        assertTrue(text,text.contains("read/decode 5.00/5.00 · pacing 0.00/0.00 · Android publish 5.00/5.00"))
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
        assertTrue(text,text.contains("read/decode 1.00/1.00 · pacing 0.00/0.00 · Android publish 8.31/8.75"))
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
