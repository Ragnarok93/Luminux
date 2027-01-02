// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.hardware.HardwareBuffer
import android.hardware.SyncFence
import android.view.SurfaceControl
import android.view.SurfaceHolder
import android.view.SurfaceView
import androidx.annotation.RequiresApi
import java.nio.ByteBuffer
import java.time.Duration
import java.util.concurrent.ArrayBlockingQueue
import kotlinx.coroutines.delay

// A single receiver writes all frames. Surface callbacks only attach or
// remove consumers. Android's release callbacks can arrive on Binder threads.
@RequiresApi(33)
internal class HardwareFrames(private val size:DesktopSize,private val vulkan:Boolean=false):AutoCloseable {
    private val baseUsage=HardwareBuffer.USAGE_COMPOSER_OVERLAY or
        HardwareBuffer.USAGE_GPU_SAMPLED_IMAGE or HardwareBuffer.USAGE_CPU_WRITE_OFTEN
    private val preserve=baseUsage or HardwareBuffer.USAGE_CPU_READ_RARELY
    private val partial=HardwareBuffer.isSupported(size.width,size.height,HardwareBuffer.RGBA_8888,1,preserve)
    private val usage=if(partial) preserve else baseUsage
    var copiedPixels=0
        private set
    private val idle=ArrayBlockingQueue<Slot>(3)
    private inner class Slot(val index:Int) {
        val buffer=HardwareBuffer.create(size.width,size.height,HardwareBuffer.RGBA_8888,1,usage)
        val dirty=FrameDamage(size)
        val lease=FrameLease<SyncFence> { idle.offer(this) }
    }
    private val slots=ArrayList<Slot>(3)
    private val layers=mutableSetOf<SurfaceControl>()
    private var latest:Slot?=null
    private var closed=false
    @Volatile var failure:String?=null
        private set
    val committed=PresentationStats()
    private val immediate=java.util.concurrent.Executor { it.run() }
    @Volatile var submitted=0L
        private set

    init {
        check(!vulkan || partial)
        System.loadLibrary("luminux-wayland")
        check(HardwareBuffer.isSupported(size.width,size.height,HardwareBuffer.RGBA_8888,1,usage))
    }

    // Binder copies the native handle. Hold a lease on the pixels until the
    // service confirms its GPU fence has signalled, even across hot unplug.
    private var generation=0L
    private var publishedNs=0L
    @Synchronized fun ticket(after:Long):BufferTicket? {
        val slot=latest ?: return null
        if(closed || generation==after) return null
        slot.lease.retain()
        return BufferTicket(slot.buffer,slot.index,generation,publishedNs) { slot.lease.release() }
    }

    private external fun write(target:HardwareBuffer,source:ByteBuffer,width:Int,height:Int,tag:Int,dirty:LongArray?):Boolean

    private suspend fun checkout():Slot {
        // The reader owns the complete source until its next frame request.
        // Keep that request pending under pressure, so the compositor can
        // coalesce damage and an idle desktop still gets its final update.
        val start=System.nanoTime()
        while(true) {
            repeat(idle.size) {
                val slot=idle.remove()
                if(slot.lease.tryAcquire { it.await(Duration.ZERO) }) return slot
                check(idle.offer(slot))
            }
            if(slots.size<3) {
                val slot=Slot(slots.size)
                slots.add(slot)
                check(slot.lease.tryAcquire { false })
                return slot
            }
            // Match the display service delivery timeout. A delayed release
            // never licenses overwriting a buffer still used by either output.
            check(System.nanoTime()-start<5_000_000_000L)
            delay(2)
        }
    }

    private fun SurfaceControl.Transaction.queue(layer:SurfaceControl,slot:Slot) {
        slot.lease.retain()
        setBuffer(layer,slot.buffer,null) { fence -> slot.lease.release(fence) }
    }

    // Only called by the desktop reader, including when no screen is attached.
    // Do not hold the surface lock while waiting on Android or copying pixels.
    suspend fun publish(source:ByteBuffer,tag:Int,damage:FrameDamage):Boolean {
        if(failure!=null) return false
        var stage="Buffer allocation or release"
        return try {
            val slot=checkout()
            stage="Hardware buffer write"
            // A slot may skip any number of frames. Accumulate their union
            // on the writer thread, touching only the released buffer's pixels.
            if(partial) for(target in slots) target.dirty.merge(damage)
            check(write(slot.buffer,source,size.width,size.height,tag,if(partial) slot.dirty.rows else null))
            copiedPixels=if(partial) slot.dirty.area else size.width*size.height
            slot.dirty.clear()
            stage="SurfaceControl submission"
            synchronized(this) {
                check(!closed && failure==null)
                if(layers.isNotEmpty()) {
                    SurfaceControl.Transaction().use { tx ->
                        for(layer in layers) tx.queue(layer,slot)
                        val start=System.nanoTime()
                        tx.addTransactionCommittedListener(immediate) {
                            committed.ack(System.nanoTime(),start,"SurfaceControl commit")
                        }
                        tx.apply()
                    }
                    submitted++
                }
                latest?.lease?.release()
                latest=slot
                publishedNs=System.nanoTime()
                generation++
            }
            true
        } catch(cancelled:kotlinx.coroutines.CancellationException) {
            throw cancelled
        } catch(_:Exception) {
            if(failure==null) failure=stage
            false
        }
    }

    @Synchronized private fun attach(layer:SurfaceControl,w:Int,h:Int) {
        if(closed || failure!=null) return
        SurfaceControl.Transaction().use { tx ->
            tx.setScale(layer,w.toFloat()/size.width,h.toFloat()/size.height)
                .setLayer(layer,1).setVisibility(layer,true)
            val frame=latest
            if(layers.add(layer) && frame!=null) {
                tx.queue(layer,frame)
                submitted++
            }
            tx.apply()
        }
    }

    @Synchronized private fun detach(layer:SurfaceControl) {
        layers.remove(layer)
        runCatching {
            SurfaceControl.Transaction().use { tx ->
                tx.setBuffer(layer,null).reparent(layer,null).apply()
            }
        }
        layer.release()
    }

    // Preserve an idle desktop if a new display rejects the layer. The next
    // guest update will use the regular bitmap path for the entire session.
    @Synchronized private fun failLayer():Bitmap? {
        if(closed) return null
        failure="Display layer"
        return latest?.let { Bitmap.wrapHardwareBuffer(it.buffer,null) }
    }

    fun view(context:Context,failed:(Bitmap?)->Unit):SurfaceView {
        val view=SurfaceView(context)
        view.isFocusable=false
        view.holder.addCallback(object:SurfaceHolder.Callback {
            private var layer:SurfaceControl?=null
            override fun surfaceCreated(holder:SurfaceHolder) {}
            override fun surfaceChanged(holder:SurfaceHolder,format:Int,width:Int,height:Int) {
                if(width<=0 || height<=0) return
                try {
                    val child=layer ?: SurfaceControl.Builder().setName("Luminux desktop")
                        .setParent(checkNotNull(view.surfaceControl)).build().also { layer=it }
                    // Finish SurfaceView's first draw. All frames go to our
                    // own child layer, leaving Android's parent untouched.
                    holder.lockCanvas()?.let { canvas ->
                        try { canvas.drawColor(Color.BLACK) }
                        finally { holder.unlockCanvasAndPost(canvas) }
                    }
                    attach(child,width,height)
                } catch(_:Exception) {
                    failed(runCatching { failLayer() }.getOrNull())
                }
            }
            override fun surfaceDestroyed(holder:SurfaceHolder) {
                layer?.let { detach(it) }
                layer=null
            }
        })
        return view
    }

    // Only the writer closes buffers. SurfaceFlinger retains its own handles.
    @Synchronized override fun close() {
        closed=true
        latest=null
        layers.clear()
        for(slot in slots) {
            slot.lease.retire()
            slot.buffer.close()
        }
        idle.clear()
        slots.clear()
    }
}
