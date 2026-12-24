// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.graphics.Bitmap
import java.io.File
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class GearsRetryTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun staticGearsRetryOnceWithFreshMotionAndSeparateMeasurements() {
        val dir=temp.root
        val link=DesktopLink(File(dir,"screen"),Resolution.HD.standard,wayland=true)
        link.frame=Bitmap.createBitmap(64,64,Bitmap.Config.ARGB_8888)
        val media=DesktopMedia(RuntimeEnvironment.getApplication(),dir,false,true,null)
        val report="zink\nMesa Zink\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\n"+
            "vulkan\nwayland\ndmabuf\ngears-xcb-copy\n"
        try {
            media.applyGraphicsReport(report,true)
            media.playDemo(link,MediaAction.GEARS)
            runBlocking {
                withTimeout(8000) {
                    suspend fun start(token:String):DesktopMotion {
                        val request=File(dir,"test-$token.request")
                        while(!request.renameTo(File(dir,"test-$token.running"))) delay(10)
                        while(link.demoMotion==null) delay(10)
                        return checkNotNull(link.demoMotion)
                    }
                    fun finish(token:String) {
                        assertTrue(File(dir,"test-$token.running").renameTo(File(dir,"test-$token.done")))
                    }
                    val pixels=IntArray(64*64)
                    val first=start("opengl-1")
                    repeat(6) { first.observe(pixels,64) }
                    finish("opengl-1")
                    val retry=start("opengl-copy-2")
                    assertNotSame(first,retry)
                    assertFalse(media.demoReady)
                    repeat(4) { n ->
                        pixels.fill(n*32)
                        retry.observe(pixels,64)
                    }
                    while(!media.demoRunning) delay(10)
                    finish("opengl-copy-2")
                    while(!media.demoReady) delay(10)
                }
            }
            assertNull(link.demoMotion)
            assertFalse(media.demoRunning)
            val results=media.testSummary(link.size,"test")
            assertTrue(results,results.contains("Xwayland copy retry. OpenGL test finished"))
            assertTrue(results,results.contains("Gears first attempt") && results.contains("0 of 3 motion changes in 6 frames"))
            assertTrue(results,results.contains("Gears Xwayland copy · "))
            assertFalse(results,results.contains("gears-xcb-copy"))
        } finally {
            media.stop()
            link.stop()
        }
    }
}
