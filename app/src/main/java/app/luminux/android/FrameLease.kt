package app.luminux.android

import java.util.Locale

internal fun useHardwareFrames(api:Int,wayland:Boolean,driver:String,enabled:Boolean)=
    api>=33 && wayland && driver==CANVAS && enabled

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
