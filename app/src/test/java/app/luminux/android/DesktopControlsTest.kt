// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.view.KeyEvent
import android.view.MotionEvent
import java.io.File
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class DesktopControlsTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun independentScreenModesRespectTheSharedLimit() {
        val phone=OutputRates(120f,listOf(60f,90f,120f))
        val external=OutputRates(60f,listOf(60f,144f))
        assertEquals(90,streamTarget(phone,external,0,90,60))
        assertEquals(144,streamTarget(phone,external,0,60,144))
        assertEquals(60,streamTarget(phone,external,60,90,144))
        assertEquals(120,streamTarget(phone,null,0,0,144))
    }

    @Test fun logicalResolutionUsesTheSameAspectRatioAndValidScales() {
        val size=Resolution.FULL_HD.standard
        assertEquals("1920 × 1080",scaledWorkspace(size,100))
        assertEquals("1600 × 900",scaledWorkspace(size,120))
        assertEquals("1280 × 720",scaledWorkspace(size,150))
        assertEquals("960 × 540",scaledWorkspace(size,200))
        assertThrows(IllegalArgumentException::class.java) { scaledWorkspace(size,0) }
    }

    @Test fun onlyConfirmedScaleChangesAreApplied() {
        runBlocking {
            val state=DesktopControls(temp.root,this)
            suspend fun respond(key:String,result:String) {
                val file=File(temp.root,"test-scale-$key.request")
                withTimeout(4000L) {
                    while(!file.isFile) delay(10)
                    assertTrue(file.renameTo(File(temp.root,"test-scale-$key.$result")))
                    while(state.applying) delay(10)
                }
            }
            state.change(125)
            state.change(150)
            assertEquals(100,state.scale)
            respond("125-1","done")
            assertEquals(125,state.scale)
            assertFalse(state.failed)
            state.change(100)
            respond("100-2","failed")
            assertEquals(125,state.scale)
            assertTrue(state.failed)
            assertTrue(temp.root.list()!!.isEmpty())
        }
    }

    @Test fun outputAckNeedsANewFrameBeforeChangingResolution() {
        runBlocking {
            val state=DesktopControls(temp.root,this)
            val current=java.util.concurrent.atomic.AtomicReference(Resolution.HD.standard)
            state.resize(Resolution.FULL_HD) { current.get() }
            val file=File(temp.root,"test-mode-1080-1.request")
            withTimeout(4000L) {
                while(!file.exists()) delay(20)
                assertTrue(file.renameTo(File(temp.root,"test-mode-1080-1.done")))
                delay(150)
                assertTrue(state.applying)
                current.set(Resolution.FULL_HD.standard)
                while(state.applying) delay(20)
            }
            assertFalse(state.failed)
        }
    }

    @Test fun twoFingerGesturesStayInTheInitialModeAndRespectDirection() {
        val g=TwoFingerGesture(20f)
        val results=mutableListOf<Pair<Int,Boolean>>()
        fun emit(steps:Int,zoom:Boolean) { results+=steps to zoom }
        g.begin(100f,100f)
        g.move(90f,115f,::emit)
        assertFalse(g.moved)
        g.move(50f,115f,::emit)
        g.move(100f,300f,::emit)
        g.begin(100f,100f)
        g.move(100f,122f,::emit)
        g.move(200f,60f,::emit)
        assertEquals(listOf(-2 to false,2 to false,1 to true,-3 to true),results)
    }

    @Test fun buttonsAndNavigationRemainIndependent() {
        assertEquals(2,pointerButtons(MotionEvent.BUTTON_TERTIARY))
        assertEquals(5,pointerButtons(MotionEvent.BUTTON_PRIMARY or MotionEvent.BUTTON_SECONDARY))
        assertEquals(0,pointerButtons(0))
        assertEquals(0xff50,hardwareSymbol(KeyEvent.KEYCODE_MOVE_HOME,0))
        assertEquals(0xff56,hardwareSymbol(KeyEvent.KEYCODE_PAGE_DOWN,0))
        assertEquals(0xff0d,hardwareSymbol(KeyEvent.KEYCODE_NUMPAD_ENTER,0))
        assertEquals('C'.code,hardwareSymbol(KeyEvent.KEYCODE_C,'C'.code))
        assertNotEquals(hardwareSymbol(KeyEvent.KEYCODE_SHIFT_LEFT,0),hardwareSymbol(KeyEvent.KEYCODE_SHIFT_RIGHT,0))
    }
}
