package app.luminux.android

import android.hardware.display.DisplayManager
import android.view.Display
import android.view.View
import android.view.Window
import androidx.compose.runtime.*
import java.util.concurrent.locks.LockSupport
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlin.math.roundToInt

// A faster mode at a different physical size could disrupt a monitor or
// change Android's layout. Preserve the current resolution on each output.
internal data class OutputMode(val width:Int,val height:Int,val hz:Float)
internal data class OutputRates(val current:Float,val supported:List<Float>) {
    val fastest get()=supported.last()
    // If the requested ceiling falls between modes, drive the next faster
    // physical mode and leave rate limiting to the desktop.
    fun request(limit:Int):Float=if(limit==0) fastest else
        supported.firstOrNull { it.roundToInt()>=limit } ?: fastest
}

internal fun outputRates(active:OutputMode,modes:List<OutputMode>,current:Float):OutputRates {
    val rates=(modes+active).filter { it.width==active.width && it.height==active.height }
        .map { it.hz }.filter { it.isFinite() && it in 1f..500f }.distinct().sorted()
    val now=current.takeIf { it.isFinite() && it in 1f..500f } ?: rates.lastOrNull() ?: 60f
    return OutputRates(now,rates.ifEmpty { listOf(now) })
}

internal fun Display.rates():OutputRates {
    fun Display.Mode.toOutput()=OutputMode(physicalWidth,physicalHeight,refreshRate)
    return outputRates(mode.toOutput(),supportedModes.map { it.toOutput() },refreshRate)
}

internal fun streamTarget(main:OutputRates?,external:OutputRates?,limit:Int,phoneHz:Int=0,monitorHz:Int=0):Int {
    val fastest=maxOf(main?.request(phoneHz) ?: 0f,external?.request(monitorHz) ?: 0f)
    val target=if(fastest>0f) fastest.roundToInt() else 60
    return if(limit==0) target else minOf(target,limit)
}

internal fun OutputRates.describe(label:String,limit:Int)=
    "$label · ${current.roundToInt()} Hz active · ${request(limit).roundToInt()} Hz requested"

// Bind to the actual window, including Presentation windows. Only vote
// while showing a desktop. Android still controls power and thermal policy.
@Composable
internal fun DesktopRefresh(window:Window,view:View,link:DesktopLink,external:Boolean) {
    val limit=link.preferredHz(external)
    val selected=if(external) link.externalRates else link.mainRates
    SideEffect {
        if(selected!=null) {
            val hz=selected.request(limit)
            val attrs=window.attributes
            if(attrs.preferredRefreshRate!=hz || attrs.preferredDisplayModeId!=0) {
                attrs.preferredDisplayModeId=0
                attrs.preferredRefreshRate=hz
                window.attributes=attrs
            }
        }
    }
    DisposableEffect(window,view,link) {
        val manager=view.context.getSystemService(DisplayManager::class.java)
        val original=window.attributes.preferredRefreshRate
        val originalMode=window.attributes.preferredDisplayModeId
        val listener=object:DisplayManager.DisplayListener,View.OnAttachStateChangeListener {
            fun update() {
                val display=view.display ?: return
                if(!display.isValid) return
                val rates=display.rates()
                if(external) link.externalRates=rates else link.mainRates=rates
            }
            override fun onDisplayChanged(id:Int)=update()
            override fun onDisplayAdded(id:Int)=update()
            override fun onDisplayRemoved(id:Int)=update()
            override fun onViewAttachedToWindow(v:View)=update()
            override fun onViewDetachedFromWindow(v:View) {}
        }
        view.addOnAttachStateChangeListener(listener)
        manager.registerDisplayListener(listener,null)
        listener.update()
        onDispose {
            manager.unregisterDisplayListener(listener)
            view.removeOnAttachStateChangeListener(listener)
            if(external) link.externalRates=null else link.mainRates=null
            val attrs=window.attributes
            attrs.preferredRefreshRate=original
            attrs.preferredDisplayModeId=originalMode
            window.attributes=attrs
        }
    }
}

// Keep fractional milliseconds in the deadline, e.g. 8.33 ms at 120 Hz.
// Skip missed slots instead of sending a burst after an idle desktop.
internal class RequestClock {
    private var next=0L
    private var rate=0
    fun waitMillis(now:Long,hz:Int)=waitNanos(now,hz)/1_000_000L

    // Xvnc has its own whole-millisecond timer. Only a decoded pixel
    // update consumes a slot. An empty reply or cursor can rearm at once.
    fun x11WaitNanos(decodedNs:Long,hz:Int,pixelUpdate:Boolean):Long =
        if(pixelUpdate) waitNanos(decodedNs,hz) else 0L

    private fun waitNanos(now:Long,hz:Int):Long {
        val period=1_000_000_000L/hz
        if(rate!=hz || now-next>=period) {
            rate=hz
            next=now
        }
        val wait=(next-now).coerceAtLeast(0)
        next+=period
        return wait
    }
}

// Called only by the blocking socket reader on Dispatchers.IO. Suspend
// for long waits and park for the fractional deadline without spinning or
// scheduling another coroutine turn on every high-refresh desktop update.
internal suspend fun awaitX11Deadline(deadline:Long):Long {
    var now=System.nanoTime()
    while(deadline-now>0L) {
        currentCoroutineContext().ensureActive()
        val left=deadline-now
        if(left>16_000_000L) delay(left/1_000_000L-1)
        else {
            LockSupport.parkNanos(left)
            if(Thread.currentThread().isInterrupted) throw InterruptedException()
        }
        now=System.nanoTime()
    }
    currentCoroutineContext().ensureActive()
    return now
}
