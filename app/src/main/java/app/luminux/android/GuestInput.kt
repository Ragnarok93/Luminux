// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.os.SystemClock
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.roundToInt

internal fun pointerButtons(state:Int):Int =
    (if(state and MotionEvent.BUTTON_PRIMARY!=0) 1 else 0) or
    (if(state and MotionEvent.BUTTON_TERTIARY!=0) 2 else 0) or
    (if(state and MotionEvent.BUTTON_SECONDARY!=0) 4 else 0)

// A DeX click can focus the window *after* the button event. Keep only
// that click eligible for capture. Focus changes alone must never trap the
// pointer, and a late grant must not undo Esc, touch or a switch to another app.
internal class MouseCapture(private val view:View,private val enabled:()->Boolean,
                            private val now:()->Long=SystemClock::uptimeMillis) {
    private var deadline=0L
    private var requested=false
    val activeOrPending get()=view.hasPointerCapture() || deadline>now()

    fun click() {
        if(!enabled() || view.hasPointerCapture()) return
        deadline=now()+750L
        requested=false
        windowFocused()
    }

    fun windowFocused() {
        if(requested || !enabled() || deadline<=now() || !view.hasWindowFocus()) return
        if(!view.isFocused && !view.requestFocus()) return
        requested=true
        view.requestPointerCapture()
    }

    fun changed(captured:Boolean) {
        if(captured && (!requested || !enabled() || !view.hasWindowFocus() || !view.isFocused ||
            deadline<=now())) view.releasePointerCapture()
        deadline=0L
        requested=false
    }

    fun release() {
        val pending=requested
        deadline=0L
        requested=false
        if(pending || view.hasPointerCapture()) view.releasePointerCapture()
    }
}

internal fun hardwareSymbol(key:Int,unicode:Int):Int=when(key) {
    KeyEvent.KEYCODE_ENTER,KeyEvent.KEYCODE_NUMPAD_ENTER -> 0xff0d
    KeyEvent.KEYCODE_DEL -> 0xff08
    KeyEvent.KEYCODE_FORWARD_DEL -> 0xffff
    KeyEvent.KEYCODE_TAB -> 0xff09
    KeyEvent.KEYCODE_ESCAPE -> 0xff1b
    KeyEvent.KEYCODE_CTRL_LEFT -> 0xffe3
    KeyEvent.KEYCODE_CTRL_RIGHT -> 0xffe4
    KeyEvent.KEYCODE_ALT_LEFT -> 0xffe9
    KeyEvent.KEYCODE_ALT_RIGHT -> 0xffea
    KeyEvent.KEYCODE_SHIFT_LEFT -> 0xffe1
    KeyEvent.KEYCODE_SHIFT_RIGHT -> 0xffe2
    KeyEvent.KEYCODE_META_LEFT -> 0xffeb
    KeyEvent.KEYCODE_META_RIGHT -> 0xffec
    KeyEvent.KEYCODE_CAPS_LOCK -> 0xffe5
    KeyEvent.KEYCODE_INSERT -> 0xff63
    KeyEvent.KEYCODE_MOVE_HOME -> 0xff50
    KeyEvent.KEYCODE_MOVE_END -> 0xff57
    KeyEvent.KEYCODE_PAGE_UP -> 0xff55
    KeyEvent.KEYCODE_PAGE_DOWN -> 0xff56
    KeyEvent.KEYCODE_SCROLL_LOCK -> 0xff14
    KeyEvent.KEYCODE_BREAK -> 0xff13
    in KeyEvent.KEYCODE_F1..KeyEvent.KEYCODE_F12 -> 0xffbe+key-KeyEvent.KEYCODE_F1
    KeyEvent.KEYCODE_DPAD_LEFT -> 0xff51
    KeyEvent.KEYCODE_DPAD_UP -> 0xff52
    KeyEvent.KEYCODE_DPAD_RIGHT -> 0xff53
    KeyEvent.KEYCODE_DPAD_DOWN -> 0xff54
    else -> desktopSymbol(unicode)
}

// Lock the gesture axis once. A scroll must never turn into a Ctrl+wheel
// zoom just because the fingers drift apart.
internal class TwoFingerGesture(private val threshold:Float) {
    private var initialY=0f
    private var initialSpan=0f
    private var zoom=false
    private var consumed=0
    var moved=false
        private set
    fun begin(y:Float,span:Float) {
        initialY=y
        initialSpan=span
        moved=false
        consumed=0
    }
    fun move(y:Float,span:Float,send:(Int,Boolean)->Unit) {
        val pinch=span-initialSpan
        val slide=y-initialY
        if(!moved) {
            if(maxOf(abs(pinch),abs(slide))<threshold) return
            zoom=abs(pinch)>abs(slide)
            moved=true
        }
        val position=((if(zoom) pinch else slide)/threshold).toInt()
        val steps=(position-consumed).coerceIn(-8,8)
        consumed=position
        if(steps!=0) send(steps,zoom)
    }
}

internal class GuestInput(private val view:View,private val link:DesktopLink,
                          private val viewport:()->Viewport,private val cancelTap:()->Unit,
                          private val tap:()->Unit) {
    private val slop=ViewConfiguration.get(view.context).scaledTouchSlop
    private val gesture=TwoFingerGesture((view.resources.displayMetrics.density*24).coerceAtLeast(1f))
    private val held=mutableMapOf<Pair<Int,Int>,Int>()
    private var mouseMask=0
    private var primaryClick=false
    private var primaryX=0f
    private var primaryY=0f
    private var startX=0f
    private var startY=0f
    private var drag=false
    private var multi=false
    private var cancelled=false
    private var x=0f
    private var y=0f
    private var escape=false
    private var scroll=0f
    private val capture=MouseCapture(view,{ link.controls.captureOnClick })

    private fun send(mask:Int) {
        mouseMask=mask
        link.pointer(mask,x.roundToInt().coerceIn(0,link.size.width-1),
            y.roundToInt().coerceIn(0,link.size.height-1))
        view.invalidate()
    }

    private fun absolute(px:Float,py:Float) {
        val rect=viewport()
        x=rect.guestX(px,link.size).toFloat()
        y=rect.guestY(py,link.size).toFloat()
    }

    private fun wheel(steps:Int,zoom:Boolean=false) {
        val ctrl=zoom && held.values.none { it==0xffe3 || it==0xffe4 }
        val mask=mouseMask
        if(ctrl) link.key(0xffe3,true)
        repeat(abs(steps.coerceIn(-8,8))) {
            send(mask or if(steps>0) 8 else 16)
            send(mask)
        }
        if(ctrl) link.key(0xffe3,false)
    }

    fun release() {
        cancelled=true
        primaryClick=false
        cancelTap()
        scroll=0f
        if(mouseMask!=0) send(0)
        for(code in held.values.toSet()) link.key(code,false)
        held.clear()
        capture.release()
    }

    fun windowFocused()=capture.windowFocused()
    fun releaseMouse() {
        if(capture.activeOrPending) release()
    }

    fun captureChanged(active:Boolean) {
        capture.changed(active)
        if(active) {
            x=link.pointerX.toFloat()
            y=link.pointerY.toFloat()
        } else if(mouseMask!=0) {
            primaryClick=false
            cancelTap()
            send(0)
        }
    }

    private fun mouse(e:MotionEvent,captured:Boolean):Boolean {
        val action=e.actionMasked
        if(action==MotionEvent.ACTION_CANCEL) {
            primaryClick=false
            cancelTap()
            send(0)
            return true
        }
        val rect=viewport()
        if(captured) {
            val relative=e.isFromSource(InputDevice.SOURCE_MOUSE_RELATIVE)
            fun delta(axis:Int,relativeAxis:Int):Float {
                val code=if(relative) axis else relativeAxis
                var value=e.getAxisValue(code)
                for(i in 0 until e.historySize) value+=e.getHistoricalAxisValue(code,i)
                return value
            }
            x=(x+delta(MotionEvent.AXIS_X,MotionEvent.AXIS_RELATIVE_X)*
                link.size.width/rect.width.coerceAtLeast(1)).coerceIn(0f,link.size.width-1f)
            y=(y+delta(MotionEvent.AXIS_Y,MotionEvent.AXIS_RELATIVE_Y)*
                link.size.height/rect.height.coerceAtLeast(1)).coerceIn(0f,link.size.height-1f)
        } else {
            if(mouseMask==0 && (e.x<rect.left || e.x>=rect.left+rect.width ||
                e.y<rect.top || e.y>=rect.top+rect.height)) return false
            absolute(e.x,e.y)
        }
        if(action==MotionEvent.ACTION_DOWN || action==MotionEvent.ACTION_BUTTON_PRESS) {
            view.requestFocus()
            // Android commonly sends DOWN and BUTTON_PRESS for one click.
            if(!captured && mouseMask==0) capture.click()
        }
        if(action==MotionEvent.ACTION_SCROLL) {
            primaryClick=false
            cancelTap()
            scroll+=e.getAxisValue(MotionEvent.AXIS_VSCROLL)
            val amount=scroll.toInt()
            scroll-=amount
            wheel(amount)
            return true
        }
        // Android may deliver both BUTTON_RELEASE and UP. Arm exactly once,
        // before forwarding the release so a quick Wayland reply cannot race it.
        val mask=if(action==MotionEvent.ACTION_UP) 0 else pointerButtons(e.buttonState)
        if(mouseMask==0 && mask!=0) {
            cancelTap()
            primaryClick=mask==1
            primaryX=x
            primaryY=y
        }
        if(mask>1 || abs(x-primaryX)*rect.width>slop*link.size.width ||
            abs(y-primaryY)*rect.height>slop*link.size.height) primaryClick=false
        if(mask==0 && mouseMask!=0) {
            if(primaryClick && (action==MotionEvent.ACTION_UP || action==MotionEvent.ACTION_BUTTON_RELEASE)) tap()
            primaryClick=false
        }
        send(mask)
        return true
    }

    fun captured(e:MotionEvent)=mouse(e,true)
    fun generic(e:MotionEvent):Boolean=when(e.actionMasked) {
        MotionEvent.ACTION_SCROLL,MotionEvent.ACTION_BUTTON_PRESS,MotionEvent.ACTION_BUTTON_RELEASE,
        MotionEvent.ACTION_HOVER_MOVE,MotionEvent.ACTION_HOVER_ENTER -> mouse(e,false)
        else -> false
    }

    fun touch(e:MotionEvent):Boolean {
        if(e.isFromSource(InputDevice.SOURCE_MOUSE) || e.getToolType(0)==MotionEvent.TOOL_TYPE_MOUSE)
            return mouse(e,false)
        val action=e.actionMasked
        if(action==MotionEvent.ACTION_DOWN) {
            view.requestFocus()
            if(capture.activeOrPending) {
                release()
                return true
            }
            startX=e.x
            startY=e.y
            drag=false
            multi=false
            cancelled=false
            absolute(startX,startY)
            send(0)
        }
        if(cancelled) return true
        if(action==MotionEvent.ACTION_CANCEL || e.pointerCount>2) {
            cancelled=true
            send(0)
            return true
        }
        if(e.pointerCount==2) {
            val span=hypot(e.getX(1)-e.x,e.getY(1)-e.y)
            val centerY=(e.y+e.getY(1))/2
            if(!multi) {
                if(drag) send(0)
                multi=true
                gesture.begin(centerY,span)
            }
            gesture.move(centerY,span,::wheel)
            if(action==MotionEvent.ACTION_POINTER_UP) {
                if(!gesture.moved && !drag && e.eventTime-e.downTime<ViewConfiguration.getLongPressTimeout()) {
                    send(4)
                    send(0)
                }
                cancelled=true
            }
            return true
        }
        if(multi) return true
        if(!drag && (abs(e.x-startX)>slop || abs(e.y-startY)>slop)) {
            drag=true
            send(1)
        }
        if(drag) {
            absolute(e.x,e.y)
            send(if(action==MotionEvent.ACTION_UP) 0 else 1)
        } else if(action==MotionEvent.ACTION_UP) {
            val secondary=e.eventTime-e.downTime>=ViewConfiguration.getLongPressTimeout()
            if(!secondary && (e.getToolType(0)==MotionEvent.TOOL_TYPE_FINGER ||
                e.getToolType(0)==MotionEvent.TOOL_TYPE_STYLUS ||
                (e.getToolType(0)==MotionEvent.TOOL_TYPE_UNKNOWN && e.isFromSource(InputDevice.SOURCE_TOUCHSCREEN)))) tap()
            send(if(secondary) 4 else 1)
            send(0)
        }
        return true
    }

    fun key(e:KeyEvent,down:Boolean):Boolean {
        if(e.keyCode==KeyEvent.KEYCODE_ESCAPE && (escape || capture.activeOrPending)) {
            escape=down
            if(down) release()
            return true
        }
        val key=e.deviceId to e.keyCode
        // Key-up may arrive with a different Shift state after a shortcut.
        val code=held[key] ?: hardwareSymbol(e.keyCode,e.getUnicodeChar(
            if(e.isShiftPressed) KeyEvent.META_SHIFT_ON else 0))
        if(code<=0) return false
        if(down) held[key]=code else {
            held.remove(key)
            if(code in held.values) return true
        }
        link.key(code,down)
        return true
    }
}
