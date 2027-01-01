// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.PointerIcon
import android.view.View
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import java.io.File
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk=[35],qualifiers="w1024dp-h640dp-land-mdpi")
class ExternalDisplayTest {
    @get:Rule val ui=createAndroidComposeRule<MainActivity>()

    @Test fun presentationUsesEveryPixelAndTheSameMouseTransform() {
        val activity=ui.activity
        val size=Resolution.FULL_HD.standard
        val file=File(activity.filesDir,"screen")
        for(wayland in listOf(false,true)) {
            val desktop=DesktopLink(file,size,wayland=wayland,nativeCutefish=wayland)
            val frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
            val bitmap=Bitmap.createBitmap(1024,640,Bitmap.Config.ARGB_8888)
            frame.eraseColor(Color.BLUE)
            desktop.frame=frame
            try {
                val monitor=GuestScreen(activity,desktop,true)
                val phone=GuestScreen(activity,desktop)
                fun render(view:GuestScreen) {
                    view.measure(View.MeasureSpec.makeMeasureSpec(1024,View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(640,View.MeasureSpec.EXACTLY))
                    view.layout(0,0,1024,640)
                    view.draw(Canvas(bitmap))
                }
                fun point(x:Int,y:Int,guestX:Int,guestY:Int) {
                    assertEquals(Color.BLUE,bitmap.getPixel(x,y))
                    val event=MotionEvent.obtain(0,0,MotionEvent.ACTION_HOVER_MOVE,x.toFloat(),y.toFloat(),0)
                    try { monitor.onHoverEvent(event) } finally { event.recycle() }
                    assertEquals(guestX,desktop.pointerX)
                    assertEquals(guestY,desktop.pointerY)
                }
                render(monitor)
                point(0,0,0,0)
                point(512,320,960,540)
                point(1023,639,1919,1079)
                render(phone)
                assertEquals(Color.BLACK,bitmap.getPixel(512,0))
                assertEquals(Color.BLUE,bitmap.getPixel(512,32))
                monitor.fillOutput=false
                render(monitor)
                assertEquals(Color.BLACK,bitmap.getPixel(512,0))
                point(0,32,0,0)
                point(1023,607,1919,1079)
            } finally {
                desktop.stop()
                frame.recycle()
                bitmap.recycle()
            }
        }
    }

    @Test fun vulkanChildFillsEachResizedMonitorWindow() {
        val activity=ui.activity
        val file=File(activity.filesDir,"screen")
        for(resolution in Resolution.entries) {
            val size=resolution.standard
            val desktop=DesktopLink(file,size,SYSTEM,direct=true)
            try {
                val monitor=GuestScreen(activity,desktop,true)
                for((w,h) in listOf(1920 to 1080,1366 to 768,1920 to 1200,2560 to 1080)) {
                    monitor.measure(View.MeasureSpec.makeMeasureSpec(w,View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(h,View.MeasureSpec.EXACTLY))
                    monitor.layout(0,0,w,h)
                    val child=monitor.getChildAt(0)
                    assertEquals(Viewport(0,0,w,h),Viewport(child.left,child.top,child.width,child.height))
                }
                assertEquals(size,desktop.size)
            } finally { desktop.stop() }
        }
    }

    @Test fun dexWindowStartsFullAndKeepsControlsReachableWithoutTouch() {
        val activity=ui.activity
        val dir=File(activity.filesDir,"display-dex").apply { mkdirs() }
        val item=Installed(dir,"Debian",Mode.PROOT,0,cutefishBase.sha)
        val external=mutableStateOf(true)
        val frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
        frame.eraseColor(Color.BLUE)
        lateinit var console:Console
        ui.runOnIdle {
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),dir,
                wayland=true,nativeCutefish=true,profile=DesktopProfile.DEBIAN,environment=DesktopEnvironment.CUTEFISH))
            checkNotNull(console.desktop).frame=frame
            activity.setContent {
                CompositionLocalProvider(LocalExternalHost provides external.value) {
                    MaterialTheme { Workspace(console) }
                }
            }
        }
        fun shortcut()=ui.runOnIdle {
            for(action in listOf(KeyEvent.ACTION_DOWN,KeyEvent.ACTION_UP)) {
                assertTrue(checkNotNull(activity.window.callback).dispatchKeyEvent(KeyEvent(0L,0L,action,KeyEvent.KEYCODE_M,0,KeyEvent.META_CTRL_ON)))
            }
        }
        ui.onNodeWithText("Stop").assertDoesNotExist()
        ui.onNodeWithContentDescription("End session").assertDoesNotExist()
        val quick=ui.onNodeWithContentDescription("Quick settings")
        quick.assertDoesNotExist()
        ui.runOnIdle {
            val root=activity.window.decorView
            val rendered=Bitmap.createBitmap(root.width,root.height,Bitmap.Config.ARGB_8888)
            root.draw(Canvas(rendered))
            assertEquals(Color.BLUE,rendered.getPixel(root.width/2,1))
            assertEquals(Color.BLUE,rendered.getPixel(root.width/2,root.height-2))
            rendered.recycle()
            // Ask the real Compose / AndroidView hierarchy which icon
            // Android should show, including before it accepts capture.
            val hover=MotionEvent.obtain(0,0,MotionEvent.ACTION_HOVER_MOVE,root.width/2f,root.height/2f,0)
            hover.source=InputDevice.SOURCE_MOUSE
            try {
                assertEquals(PointerIcon.getSystemIcon(activity,PointerIcon.TYPE_NULL),
                    root.onResolvePointerIcon(hover,0))
            } finally { hover.recycle() }
        }
        shortcut()
        ui.onNodeWithText("Stop").assertIsDisplayed()
        ui.onNodeWithContentDescription("Full screen").assertIsDisplayed()
        shortcut()
        ui.onNodeWithText("Stop").assertDoesNotExist()
        ui.runOnIdle { activity.onBackPressedDispatcher.onBackPressed() }
        ui.onNodeWithText("Stop").assertIsDisplayed()
        ui.onNodeWithContentDescription("Full screen").performClick()
        ui.runOnIdle { external.value=false }
        // Cutefish also starts edge-to-edge on the phone. The shortcut
        // must control the current display after changing DeX hosts.
        ui.onNodeWithText("Stop").assertDoesNotExist()
        quick.assertIsDisplayed().performClick()
        ui.onNodeWithText("Stop").assertIsDisplayed()
        quick.assertDoesNotExist()
        ui.onNodeWithContentDescription("Full screen").performClick()
        shortcut()
        ui.onNodeWithText("Stop").assertIsDisplayed()
        shortcut()
        ui.onNodeWithText("Stop").assertDoesNotExist()
        quick.assertIsDisplayed()
        ui.runOnIdle { activity.onBackPressedDispatcher.onBackPressed() }
        ui.onNodeWithText("Stop").assertIsDisplayed()
        ui.runOnIdle { external.value=true }
        quick.assertDoesNotExist()
        ui.onNodeWithText("Stop").assertDoesNotExist()
        ui.runOnIdle {
            assertTrue(activity.window.callback is DesktopShortcut)
            console.desktop?.stop()
        }
    }
}
