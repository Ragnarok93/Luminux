// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.Activity
import android.graphics.Bitmap
import android.os.Looper
import android.view.InputDevice
import android.view.MotionEvent
import android.view.View
import android.view.inputmethod.InputMethodManager
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class TextTapTest {
    @Test fun onlyOneRecentLocalClickMayOpenTheIme() {
        var now=4000L
        var count=0
        val gate=DesktopTextTap { now }
        val requests=mutableListOf<Runnable>()
        fun hint()=gate.hint { requests.add(it) }
        fun tap()=gate.arm { count++ }
        fun drain() { requests.forEach { it.run() }; requests.clear() }
        hint()
        assertTrue(requests.isEmpty())
        tap()
        repeat(50) { hint() }
        assertEquals(1,requests.size)
        now+=550
        drain()
        hint()
        drain()
        assertEquals(1,count)
        tap()
        hint()
        now+=1001
        drain()
        tap()
        hint()
        gate.cancel()
        drain()
        tap()
        hint()
        tap()
        drain()
        assertEquals(1,count)
        hint()
        drain()
        assertEquals(2,count)
    }

    private fun link(cutefish:Boolean=true)=DesktopLink(
        File(RuntimeEnvironment.getApplication().filesDir,"screen"),Resolution.HD.standard,
        wayland=true,nativeCutefish=cutefish)

    private fun motion(action:Int,x:Float,mouse:Boolean=false,buttons:Int=0,elapsed:Long=20):MotionEvent {
        val props=MotionEvent.PointerProperties().apply {
            id=0
            toolType=if(mouse) MotionEvent.TOOL_TYPE_MOUSE else MotionEvent.TOOL_TYPE_FINGER
        }
        val coords=MotionEvent.PointerCoords().also { it.x=x; it.y=40f }
        return MotionEvent.obtain(100,100+elapsed,action,1,arrayOf(props),arrayOf(coords),0,
            buttons,1f,1f,0,0,if(mouse) InputDevice.SOURCE_MOUSE else InputDevice.SOURCE_TOUCHSCREEN,0)
    }

    @Test fun primaryClicksExcludeDragsRightClicksAndLongPress() {
        val desktop=link()
        val view=View(RuntimeEnvironment.getApplication())
        var clicks=0
        val input=GuestInput(view,desktop,{ Viewport(0,0,1280,720) },{}) { clicks++ }
        fun send(action:Int,x:Float=20f,mouse:Boolean=false,buttons:Int=0,elapsed:Long=20) {
            val event=motion(action,x,mouse,buttons,elapsed)
            try { assertTrue(input.touch(event)) } finally { event.recycle() }
        }
        send(MotionEvent.ACTION_DOWN)
        send(MotionEvent.ACTION_UP)
        send(MotionEvent.ACTION_DOWN,mouse=true,buttons=MotionEvent.BUTTON_PRIMARY)
        send(MotionEvent.ACTION_BUTTON_PRESS,mouse=true,buttons=MotionEvent.BUTTON_PRIMARY)
        send(MotionEvent.ACTION_BUTTON_RELEASE,mouse=true)
        send(MotionEvent.ACTION_UP,mouse=true)
        assertEquals(2,clicks)
        for(mouse in listOf(false,true)) {
            val mask=if(mouse) MotionEvent.BUTTON_PRIMARY else 0
            send(MotionEvent.ACTION_DOWN,mouse=mouse,buttons=mask)
            send(MotionEvent.ACTION_MOVE,300f,mouse,mask)
            send(MotionEvent.ACTION_UP,300f,mouse)
            send(MotionEvent.ACTION_DOWN,mouse=mouse,buttons=mask)
            send(MotionEvent.ACTION_CANCEL,mouse=mouse)
        }
        send(MotionEvent.ACTION_DOWN,mouse=true,buttons=MotionEvent.BUTTON_SECONDARY)
        send(MotionEvent.ACTION_UP,mouse=true)
        send(MotionEvent.ACTION_DOWN)
        send(MotionEvent.ACTION_UP,elapsed=1500)
        assertEquals(2,clicks)
    }

    @Test fun cutefishTextHintReachesTheAttachedAndroidEditor() {
        assertNull(link(false).textTap)
        Robolectric.buildActivity(Activity::class.java).setup().use { controller ->
            val activity=controller.get()
            val desktop=link()
            desktop.frame=Bitmap.createBitmap(1280,720,Bitmap.Config.ARGB_8888)
            val view=GuestScreen(activity,desktop)
            activity.setContentView(view)
            controller.windowFocusChanged(true)
            val main=shadowOf(Looper.getMainLooper())
            main.idle()
            view.layout(0,0,1280,720)
            val ime=shadowOf(activity.getSystemService(InputMethodManager::class.java))
            val gate=checkNotNull(desktop.textTap)
            fun hint() { gate.hint { it.run() }; main.idle() }
            assertTrue(view.onCheckIsTextEditor())
            assertFalse(GuestScreen(activity,desktop,true).onCheckIsTextEditor())
            hint()
            assertFalse(ime.isSoftInputVisible)
            for(action in listOf(MotionEvent.ACTION_DOWN,MotionEvent.ACTION_UP)) {
                val event=motion(action,500f)
                try { assertTrue(view.onTouchEvent(event)) } finally { event.recycle() }
            }
            assertFalse(ime.isSoftInputVisible)
            hint()
            assertTrue(ime.isSoftInputVisible)
        }
    }
}
