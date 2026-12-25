// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.util.Locale

// Freeze one measurement per demo attempt. Time spent waiting for updates is
// included even on a static or stalled desktop. Presenter replies can straddle
// either boundary, so report their counts independently of desktop updates.
internal class DemoMetrics(
    private val start:Long,
    private val size:DesktopSize,
    private val target:Int,
    private val phone:PresentationStats,
    private val monitor:PresentationStats
) {
    private val firstPhone=phone.counts()
    private val firstMonitor=monitor.counts()
    private var modeChanged=false
    private var finished=false
    private var frames=0
    private var previous=start
    private var firstDelayNs=0L
    private var setupTotal=0L
    private var captureTotal=0L
    private var transferTotal=0L
    private var rearmTotal=0L
    // Bound all diagnostics even if a guest ignores its requested rate.
    // 16K intervals cover the full 28 second timeout at 500 Hz.
    private val intervals=LongArray(16384)
    private val waits=IntArray(intervals.size)
    private val rearm=IntArray(intervals.size)
    private var gaps=0
    private var timed=0
    // A fallback can occur mid-test. Never combine different capture paths,
    // or average an unavailable commit timestamp as zero.
    private class CaptureSamples {
        var frames=0
        var valid=0
        var requestToCommit=0L
        var commitToReady=0L
    }
    private val captures=Array(WaylandCapturePath.entries.size) { CaptureSamples() }

    @Synchronized fun record(now:Long,current:DesktopSize,hz:Int,transferNs:Long,
                             setupUs:Int,captureUs:Int,wayland:Boolean,rearmUs:Int=0,
                             path:WaylandCapturePath?=null,commitToReadyUs:Int=-1) {
        if(finished || now<previous) return
        if(size!=current || hz!=target) modeChanged=true
        if(frames==0) firstDelayNs=now-start
        if(frames>0) intervals[gaps++%intervals.size]=now-previous
        previous=now
        // The first frame may have waited for damage long before Linux
        // acknowledged this test. Don't charge it to this attempt.
        if(wayland && frames>0) {
            setupTotal+=setupUs
            captureTotal+=captureUs
            rearmTotal+=rearmUs
            waits[timed%waits.size]=captureUs
            rearm[timed%rearm.size]=rearmUs
            transferTotal+=transferNs
            timed++
            if(path!=null) {
                val samples=captures[path.ordinal]
                samples.frames++
                if(commitToReadyUs in 0..captureUs) {
                    samples.requestToCommit+=captureUs-commitToReadyUs
                    samples.commitToReady+=commitToReadyUs
                    samples.valid++
                }
            }
        }
        frames++
    }

    @Synchronized fun summary(now:Long):String {
        finished=true
        val end=maxOf(previous,now)
        val duration=end-start
        if(duration<=0) return "No timed sample"
        return buildString {
            append(String.format(Locale.ROOT,"%d updates in %.2f s · %.1f FPS",
                frames,duration/1e9,frames*1e9/duration))
            if(modeChanged) append(" · Mode changed")
            else append(" · ${size.geometry} at $target FPS target")
            if(frames>0) append(String.format(Locale.ROOT,
                "\nTest boundaries · %.2f ms to first update · %.2f ms after last update",
                firstDelayNs/1e6,(end-previous)/1e6))
            if(gaps>0) {
                val n=minOf(gaps,intervals.size)
                val sorted=intervals.copyOf(n).apply { sort() }
                append(String.format(Locale.ROOT,
                    "\nUpdate intervals · %.2f ms median · %.2f ms p95 · %.2f ms p99 · %.2f ms max",
                    sorted[(n-1)/2]/1e6,sorted[(95*n-1)/100]/1e6,sorted[(99*n-1)/100]/1e6,sorted.last()/1e6))
                if(!modeChanged) {
                    val late=sorted.count { it>1_500_000_000L/target }
                    append(" · $late/$n over 1.5 periods")
                }
            }
            if(timed>0) {
                append(String.format(Locale.ROOT,
                    "\nWayland averages · %.2f ms setup · %.2f ms wait for frame · %.2f ms Android transfer",
                    setupTotal/1e3/timed,captureTotal/1e3/timed,transferTotal/1e6/timed))
                val n=minOf(timed,waits.size)
                fun p95(values:IntArray)=values.copyOf(n).apply { sort() }[(95*n-1)/100]/1e3
                append(String.format(Locale.ROOT,
                    "\nWayland capture · %.2f ms ready to next request avg · %.2f ms p95 · %.2f ms frame wait p95",
                    rearmTotal/1e3/timed,p95(rearm),p95(waits)))
                for(path in WaylandCapturePath.entries) {
                    val samples=captures[path.ordinal]
                    if(samples.frames==0) continue
                    append("\nCapture path · ${path.label} · ${samples.valid}/${samples.frames} timed")
                    if(samples.valid==0) continue
                    append(String.format(Locale.ROOT,
                        "\nFrame wait averages · %.2f ms request to commit · %.2f ms commit to ready",
                        samples.requestToCommit/1e3/samples.valid,samples.commitToReady/1e3/samples.valid))
                    append(if(path==WaylandCapturePath.EXT_DMABUF)
                        " (includes delivery, sync and guest tile copy)" else " (includes delivery and readback)")
                }
            }
            fun replies(label:String,first:PresentationStats.Counts,last:PresentationStats.Counts) {
                val completed=last.completed-first.completed
                val skipped=last.skipped-first.skipped
                if(completed>0 || skipped>0) {
                    append(String.format(Locale.ROOT,"\n%s · %d completed · %.1f/s · %d superseded before submit",
                        label,completed,completed*1e9/duration,skipped))
                    val buffers=last.buffers-first.buffers
                    if(buffers>0) append(String.format(Locale.ROOT," · %.2f ms ready to send",
                        (last.queueNs-first.queueNs)/1e6/buffers))
                }
            }
            replies("Phone",firstPhone,phone.counts())
            replies("Monitor",firstMonitor,monitor.counts())
        }
    }
}
