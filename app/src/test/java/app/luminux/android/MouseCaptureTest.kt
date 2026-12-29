// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.graphics.Bitmap
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.PointerIcon
import android.view.View
import java.io.File
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class MouseCaptureTest {
    private val context:Context get()=RuntimeEnvironment.getApplication()
    private class Target(context:Context):View(context) {
        var window=false
        var captured=false
        var requests=0
        override fun isFocused()=true
        override fun hasWindowFocus()=window
        override fun hasPointerCapture()=captured
        override fun requestPointerCapture() { requests++ }
        override fun releasePointerCapture() { captured=false }
    }

    @Test fun onlyAnExplicitRecentClickCanCaptureAfterWindowFocus() {
        val target=Target(context)
        var enabled=false
        var now=100L
        val capture=MouseCapture(target,{enabled},{now})
        capture.click()
        enabled=true
        target.window=true
        capture.windowFocused()
        assertEquals(0,target.requests)
        target.window=false
        capture.click()
        now+=1000
        target.window=true
        capture.windowFocused()
        assertEquals(0,target.requests)
        target.window=false
        capture.click()
        now+=100
        target.window=true
        capture.windowFocused()
        capture.windowFocused()
        assertEquals(1,target.requests)
        target.captured=true
        capture.changed(true)
        assertTrue(target.captured)
        capture.release()
        assertFalse(target.captured)
        capture.changed(false)
        capture.windowFocused()
        assertEquals(1,target.requests)
        // A device may ignore a request. A new click must still work.
        capture.click()
        now+=1000
        assertFalse(capture.activeOrPending)
        capture.click()
        assertEquals(3,target.requests)
        enabled=false
        target.captured=true
        capture.changed(true)
        assertFalse(target.captured)
    }

    @Test fun escapeAndTouchRejectDelayedGrantsAndReleaseActiveCapture() {
        val target=Target(context).apply { window=true }
        val link=DesktopLink(File(context.filesDir,"screen"),Resolution.HD.standard)
        link.controls.captureOnClick=true
        val input=GuestInput(target,link,{Viewport(0,0,1280,720)},{}) {}
        fun down(mouse:Boolean) {
            val event=MotionEvent.obtain(1,1,MotionEvent.ACTION_DOWN,100f,100f,0)
            event.source=if(mouse) InputDevice.SOURCE_MOUSE else InputDevice.SOURCE_TOUCHSCREEN
            try { assertTrue(input.touch(event)) } finally { event.recycle() }
        }
        try {
            down(true)
            assertEquals(1,target.requests)
            assertTrue(input.key(KeyEvent(KeyEvent.ACTION_DOWN,KeyEvent.KEYCODE_ESCAPE),true))
            assertTrue(input.key(KeyEvent(KeyEvent.ACTION_UP,KeyEvent.KEYCODE_ESCAPE),false))
            target.captured=true
            input.captureChanged(true)
            assertFalse(target.captured)
            input.captureChanged(false)
            down(true)
            target.captured=true
            input.captureChanged(true)
            assertTrue(target.captured)
            down(false)
            assertFalse(target.captured)
        } finally { link.stop() }
    }

    @Test fun linuxOwnsTheIconOnlyInItsViewportOnBothDisplays() {
        val hidden=PointerIcon.getSystemIcon(context,PointerIcon.TYPE_NULL)
        for(wayland in listOf(false,true)) {
            val link=DesktopLink(File(context.filesDir,"screen"),Resolution.HD.standard,
                wayland=wayland,nativeCutefish=wayland)
            val image=Bitmap.createBitmap(16,9,Bitmap.Config.ARGB_8888)
            try {
                for(external in listOf(false,true)) {
                    val view=GuestScreen(context,link,external)
                    fun layout() {
                        view.measure(View.MeasureSpec.makeMeasureSpec(1024,View.MeasureSpec.EXACTLY),
                            View.MeasureSpec.makeMeasureSpec(640,View.MeasureSpec.EXACTLY))
                        view.layout(0,0,1024,640)
                    }
                    layout()
                    fun icon(y:Float,source:Int=InputDevice.SOURCE_MOUSE):PointerIcon? {
                        val event=MotionEvent.obtain(1,1,MotionEvent.ACTION_HOVER_MOVE,500f,y,0)
                        event.source=source
                        return try { view.onResolvePointerIcon(event,0) } finally { event.recycle() }
                    }
                    assertNotEquals(hidden,icon(300f))
                    link.frame=image
                    if(!wayland) {
                        assertNotEquals(hidden,icon(300f))
                        link.updateCursor(GuestCursor(1,1,0,0,ByteArray(4),byteArrayOf(-128)))
                        view.refreshCursor()
                    }
                    for(on in listOf(false,true)) {
                        link.controls.captureOnClick=on
                        assertEquals(hidden,icon(300f))
                        assertEquals(hidden,icon(300f,InputDevice.SOURCE_TOUCHPAD))
                        assertNotEquals(hidden,icon(300f,InputDevice.SOURCE_STYLUS))
                        assertEquals(external,icon(0f)==hidden)
                    }
                    view.fillOutput=false
                    layout()
                    assertNotEquals(hidden,icon(31f))
                    assertEquals(hidden,icon(32f))
                    assertNotEquals(hidden,icon(608f))
                    link.updateCursor(null)
                    link.frame=null
                }
            } finally {
                link.stop()
                image.recycle()
            }
        }
    }
}
