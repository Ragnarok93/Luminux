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
                    val first=start("opengl-copy-1")
                    repeat(6) { first.observe(pixels,64) }
                    finish("opengl-copy-1")
                    val retry=start("opengl-2")
                    assertNotSame(first,retry)
                    assertFalse(media.demoReady)
                    repeat(4) { n ->
                        pixels.fill(n*32)
                        retry.observe(pixels,64)
                    }
                    while(!media.demoRunning) delay(10)
                    finish("opengl-2")
                    while(!media.demoReady) delay(10)
                }
            }
            assertNull(link.demoMotion)
            assertFalse(media.demoRunning)
            val results=media.testSummary(link.size,"test")
            assertTrue(results,results.contains("Default Xwayland retry. OpenGL test finished"))
            assertTrue(results,results.contains("Gears Xwayland copy") && results.contains("0 of 3 motion changes in 6 frames"))
            assertTrue(results,results.contains("Gears default retry · "))
            assertFalse(results,results.contains("gears-xcb-copy"))
        } finally {
            media.stop()
            link.stop()
        }
    }

    @Test fun successfulCopyRunsOnlyOnceAndNativeModesKeepSeparateResults() {
        val dir=temp.root
        val link=DesktopLink(File(dir,"screen"),Resolution.HD.standard,wayland=true)
        link.frame=Bitmap.createBitmap(64,64,Bitmap.Config.ARGB_8888)
        val media=DesktopMedia(RuntimeEnvironment.getApplication(),dir,false,true,null)
        val report="zink\nMesa Zink\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\n"+
            "vulkan\nwayland\ndmabuf\ngears-xcb-copy\n"
        try {
            media.applyGraphicsReport(report.replace("dmabuf","shm"),true)
            media.playDemo(link,MediaAction.CUBE,compare=true)
            assertTrue(media.demoReady)
            media.applyGraphicsReport(report,true)
            runBlocking {
                withTimeout(8000) {
                    suspend fun runDemo(name:String) {
                        val active=File(dir,"test-$name.running")
                        while(!File(dir,"test-$name.request").renameTo(active)) delay(10)
                        while(link.demoMotion==null) delay(10)
                        val motion=checkNotNull(link.demoMotion)
                        repeat(4) { i -> motion.observe(IntArray(64*64) { i*32 },64) }
                        if(name.startsWith("vulkan")) File(dir,"test-$name.wayland-ok").createNewFile()
                        assertTrue(active.renameTo(File(dir,"test-$name.done")))
                    }
                    media.playDemo(link,MediaAction.GEARS)
                    runDemo("opengl-copy-1")
                    while(!media.demoReady) delay(10)
                    media.playDemo(link,MediaAction.CUBE,compare=true)
                    runDemo("vulkan-fifo-2")
                    runDemo("vulkan-mailbox-3")
                    runDemo("vulkan-mailbox-copy-4")
                    while(!media.demoReady) delay(10)
                    assertNull(media.activeCubeMode)
                    val comparison=checkNotNull(media.cubeComparison)
                    media.playDemo(link,MediaAction.CUBE)
                    runDemo("vulkan-5")
                    while(!media.demoReady) delay(10)
                    assertEquals(comparison,media.cubeComparison)
                }
            }
            val text=media.testSummary(link.size,"test")
            assertTrue(text,text.contains("Gears · Xwayland copy · OpenGL test finished"))
            assertTrue(text,text.contains("Cube · Native Wayland finished. Vulkan test finished"))
            assertFalse(text.contains("retry"))
            for(mode in listOf("FIFO","Mailbox","Mailbox with shared memory")) {
                assertTrue(text,text.contains("$mode requested · Native Wayland finished"))
            }
            assertFalse(dir.listFiles()!!.any { it.name.startsWith("test-") })
        } finally {
            media.stop()
            link.stop()
        }
    }
}
