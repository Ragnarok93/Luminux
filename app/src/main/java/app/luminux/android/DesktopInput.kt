package app.luminux.android

import android.text.InputType
import android.view.KeyEvent
import android.view.View
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import java.nio.ByteBuffer
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

// A guest hint is useful only after a local primary click. Consume at most
// one per click, including while Android's main thread is busy. A newer tap,
// window focus loss or detachment invalidates even an already queued hint.
internal class DesktopTextTap(private val now:()->Long={ android.os.SystemClock.uptimeMillis() }) {
    private class Click(val at:Long,val show:()->Unit) {
        val queued=AtomicBoolean()
    }
    private val current=AtomicReference<Click?>()
    fun arm(show:()->Unit) { current.set(Click(now(),show)) }
    fun cancel() { current.set(null) }
    fun hint(post:(Runnable)->Unit) {
        val tap=current.get() ?: return
        if(!tap.queued.compareAndSet(false,true)) return
        post(Runnable {
            if(current.compareAndSet(tap,null) && now()-tap.at in 0L..1000L) tap.show()
        })
    }
}

// RFB uses X keysyms. Non-Latin-1 text uses the Unicode keysym range.
internal fun desktopSymbol(point:Int):Int = when(point) {
    8 -> 0xff08
    9 -> 0xff09
    10,13 -> 0xff0d
    27 -> 0xff1b
    in 32..126, in 160..255 -> point
    in 256..0xd7ff, in 0xe000..0x10ffff -> 0x01000000 or point
    else -> 0
}

// One queue entry contains both halves of every keystroke, including paste.
internal fun keyStrokes(symbols:IntArray):ByteArray {
    val bytes=ByteBuffer.allocate(symbols.size*16)
    for(symbol in symbols) {
        bytes.putInt(0x04010000).putInt(symbol)
        bytes.putInt(0x04000000).putInt(symbol)
    }
    return bytes.array()
}

internal class DesktopInput(view:View,info:EditorInfo,private val send:(IntArray)->Boolean):
    BaseInputConnection(view,true) {
    init {
        info.inputType=InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or
            InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
        info.imeOptions=EditorInfo.IME_FLAG_NO_EXTRACT_UI or EditorInfo.IME_FLAG_NO_FULLSCREEN or
            EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING or EditorInfo.IME_ACTION_NONE
        info.initialSelStart=0
        info.initialSelEnd=0
    }
    // Only the current preedit belongs to Android. Linux owns the document,
    // selection and caret. Don't retain committed text or mirror the clipboard.
    private var composing=IntArray(0)
    private var active=true
    private fun replace(text:CharSequence?,keep:Boolean):Boolean {
        if(!active || text==null || text.length>8192) return false
        val next=text.toString().replace("\r\n","\n").codePoints()
            .map(::desktopSymbol).filter { it!=0 }.toArray()
        var common=0
        while(common<minOf(composing.size,next.size) && composing[common]==next[common]) common++
        val erase=composing.size-common
        val changes=IntArray(erase+next.size-common) {
            if(it<erase) 0xff08 else next[common+it-erase]
        }
        if(changes.isNotEmpty() && !send(changes)) return false
        composing=if(keep) next else IntArray(0)
        return true
    }
    override fun commitText(text:CharSequence?,newCursorPosition:Int)=replace(text,false)
    override fun setComposingText(text:CharSequence?,newCursorPosition:Int)=replace(text,true)
    override fun finishComposingText():Boolean {
        composing=IntArray(0)
        return true
    }
    override fun deleteSurroundingText(beforeLength:Int,afterLength:Int):Boolean {
        if(!active || beforeLength !in 0..4096 || afterLength !in 0..4096) return false
        finishComposingText()
        return send(IntArray(beforeLength+afterLength){ if(it<beforeLength) 0xff08 else 0xffff })
    }
    override fun deleteSurroundingTextInCodePoints(beforeLength:Int,afterLength:Int)=
        deleteSurroundingText(beforeLength,afterLength)
    override fun performEditorAction(actionCode:Int):Boolean {
        finishComposingText()
        return active && send(intArrayOf(0xff0d))
    }
    override fun sendKeyEvent(event:KeyEvent):Boolean {
        finishComposingText()
        return active && super.sendKeyEvent(event)
    }
    override fun closeConnection() {
        active=false
        finishComposingText()
        super.closeConnection()
    }
}
