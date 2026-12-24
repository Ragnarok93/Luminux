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
    private var maxGapNs=0L
    private var setupTotal=0L
    private var captureTotal=0L
    private var transferTotal=0L
    private var timed=0

    @Synchronized fun record(now:Long,current:DesktopSize,hz:Int,transferNs:Long,
                             setupUs:Int,captureUs:Int,wayland:Boolean) {
        if(finished || now<previous) return
        if(size!=current || hz!=target) modeChanged=true
        maxGapNs=maxOf(maxGapNs,now-previous)
        previous=now
        // The first frame may have waited for damage long before Linux
        // acknowledged this test. Don't charge it to this attempt.
        if(wayland && frames>0) {
            setupTotal+=setupUs
            captureTotal+=captureUs
            transferTotal+=transferNs
            timed++
        }
        frames++
    }

    @Synchronized fun summary(now:Long):String {
        finished=true
        val end=maxOf(previous,now)
        val duration=end-start
        if(duration<=0) return "No timed sample"
        val longest=maxOf(maxGapNs,end-previous)
        return buildString {
            append(String.format(Locale.ROOT,"%d updates in %.2f s · %.1f FPS · %.1f ms longest gap",
                frames,duration/1e9,frames*1e9/duration,longest/1e6))
            if(modeChanged) append(" · Mode changed")
            else append(" · ${size.geometry} at $target FPS target")
            if(timed>0) {
                append(String.format(Locale.ROOT,
                    "\nWayland averages · %.2f ms setup · %.2f ms wait for frame · %.2f ms Android transfer",
                    setupTotal/1e3/timed,captureTotal/1e3/timed,transferTotal/1e6/timed))
            }
            fun replies(label:String,first:PresentationStats.Counts,last:PresentationStats.Counts) {
                val completed=last.completed-first.completed
                val skipped=last.skipped-first.skipped
                if(completed>0 || skipped>0) {
                    append(String.format(Locale.ROOT,"\n%s · %d completed · %.1f/s · %d skipped",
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
