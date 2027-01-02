package app.luminux.android

import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

// One UI task per burst. The receiver reads the newest published slot.
// Register and remove views only on the UI thread, including during resize.
internal class FrameWakeups(private val post:(Runnable)->Unit) {
    private val queued=AtomicBoolean()
    private val listeners=java.util.concurrent.CopyOnWriteArraySet<()->Unit>()
    fun attach(listener:()->Unit) { listeners.add(listener) }
    fun detach(listener:()->Unit) { listeners.remove(listener) }
    private val notifyViews=Runnable {
        queued.set(false)
        for(listener in listeners) listener()
    }
    fun published() {
        if(listeners.isNotEmpty() && queued.compareAndSet(false,true)) post(notifyViews)
    }
}

internal fun useHardwareFrames(api:Int,wayland:Boolean,driver:String,enabled:Boolean)=
    api>=33 && enabled && driver.isNotEmpty() && (wayland || driver!=CANVAS)

// The publisher owns one reference to the last complete frame even while
// the view is absent. Each screen takes another until Android releases it.
internal class FrameLease<F:AutoCloseable>(private val available:()->Unit) {
    private var references=0
    private val fences=ArrayList<F>(2)
    private var retired=false

    @Synchronized fun acquire():List<F> {
        check(!retired && references==0)
        references=1
        return if(fences.isEmpty()) emptyList() else fences.toList().also { fences.clear() }
    }
    // Check readiness before taking ownership. A single delayed output must
    // leave all fences intact and the slot eligible for a later retry.
    @Synchronized fun tryAcquire(ready:(F)->Boolean):Boolean {
        check(!retired && references==0)
        if(!fences.all(ready)) return false
        references=1
        fences.forEach { it.close() }
        fences.clear()
        return true
    }
    @Synchronized fun retain() {
        check(!retired && references>0)
        references++
    }
    @Synchronized fun release(fence:F?=null) {
        if(retired) { fence?.close(); return }
        check(references>0)
        if(fence!=null) fences.add(fence)
        if(--references==0) available()
    }
    @Synchronized fun retire() {
        retired=true
        fences.forEach { it.close() }
        fences.clear()
    }
}

// Time the Android transfer stage. Exclude the blocking wait for guest damage,
// the user's frame cap, and the time Android takes to scan out a submitted frame.
internal class TransferStats(private val full:Int=0) {
    private val pixels=IntArray(120)
    private val samples=LongArray(120)
    private var total=0L
    private var count=0
    private var next=0
    @Synchronized fun record(ns:Long,copied:Int=full) {
        if(ns<0) return
        pixels[next]=copied
        total+=ns-samples[next]
        samples[next]=ns
        count=minOf(count+1,samples.size)
        next=(next+1)%samples.size
    }
    @Synchronized fun summary():String? {
        if(count==0) return null
        val sorted=samples.copyOf(count).apply { sort() }
        val time=String.format(Locale.ROOT,"Android transfer · %.2f ms avg · %.2f ms p95 · %d frames",
            total/1e6/count,sorted[(95*count-1)/100]/1e6,count)
        if(full==0) return time
        val partial=(0 until count).count { pixels[it]<full }
        return time+String.format(Locale.ROOT,"\nAndroid pixel copy · %.1f%% of full frames · %d/%d partial",
            pixels.sum()*100.0/full/count,partial,count)
    }
}

// A static desktop may legitimately stop sending frames. Exclude gaps over
// 100 ms from the active cadence and never convert idle time to lost frames.
internal class UpdateCadence {
    private var previous=0L
    private var target=0
    private val intervals=LongArray(120)
    private var count=0
    private var next=0
    @Synchronized fun record(now:Long,hz:Int) {
        val elapsed=now-previous
        previous=now
        if(target!=hz) { target=hz; count=0; next=0; return }
        if(elapsed !in 1L..100_000_000L) return
        intervals[next]=elapsed
        count=minOf(count+1,intervals.size)
        next=(next+1)%intervals.size
    }
    @Synchronized fun summary():String? {
        if(count==0) return null
        val sorted=intervals.copyOf(count).apply { sort() }
        val late=sorted.count { it*target>1_500_000_000L }
        return String.format(Locale.ROOT,"Recent active intervals · %.1f FPS · %.2f ms median · %.2f ms p95 · %d/%d over 1.5 periods",
            1e9*count/sorted.sum(),sorted[(count-1)/2]/1e6,sorted[(95*count-1)/100]/1e6,late,count)
    }
}

// Count frames superseded between actual submissions. Neither a completed
// queue operation nor a committed transaction is proof of physical scanout.
internal class PresentationStats {
    private var last=0L
    private var completed=0L
    private var skipped=0L
    private var path=""
    private val times=LongArray(120)
    private val rate=DesktopRate()
    private var buffers=0L
    private var queueNs=0L
    internal data class Counts(val completed:Long,val skipped:Long,val buffers:Long,val queueNs:Long)
    @Synchronized fun counts()=Counts(completed,skipped,buffers,queueNs)
    @Synchronized fun reconnect() { last=0L }
    @Synchronized fun submit(sequence:Long,readyToSendNs:Long?=null) {
        if(readyToSendNs!=null && readyToSendNs>=0) {
            buffers++
            queueNs+=readyToSendNs
        }
        if(last!=0L && sequence>last) skipped+=sequence-last-1
        last=sequence
    }
    @Synchronized fun ack(now:Long,started:Long,backend:String) {
        path=backend
        rate.record(now)
        times[(completed++%times.size).toInt()]=(now-started).coerceAtLeast(0)
    }
    @Synchronized fun describe(display:String):String? {
        if(completed==0L) return null
        val n=minOf(completed,times.size.toLong()).toInt()
        val sorted=times.copyOf(n).apply { sort() }
        return String.format(Locale.ROOT,"%s · %s · %s · Reply %.2f ms p95 · %d completed · %d skipped",
            display,path,rate.label(System.nanoTime()),sorted[(95*n-1)/100]/1e6,completed,skipped)
    }
}
