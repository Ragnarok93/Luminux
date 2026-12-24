package app.luminux.android

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class DemoMotionTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun smallStepsCountOnlyOncePerSignificantDisplacement() {
        val motion=DesktopMotion()
        val source=ByteBuffer.allocateDirect(128*128*4).order(ByteOrder.LITTLE_ENDIAN).asIntBuffer()
        val reader=source.asReadOnlyBuffer()
        reader.position(32)
        motion.observe(reader,128)
        // Eight sampled pixels per incoming frame. At high refresh rates
        // no pair of adjacent frames clears the 24-sample threshold.
        repeat(9) { y ->
            repeat(8) { x -> source.put(y*8*128+x*8,0x00ff00) }
            motion.observe(reader,128)
            assertEquals((y+1)/3,motion.updates)
        }
        assertTrue(motion.moving)
        assertEquals(32,reader.position())
        assertFalse(DemoOutcome(MediaResult.COMPLETE,motion,null).retryGears(true,true))
    }

    @Test fun repeatedFlickerIsNotCountedAsAccumulatedMotion() {
        val motion=DesktopMotion()
        val pixels=IntArray(128*128)
        repeat(50) { frame ->
            repeat(12) { x -> pixels[x*8]=if(frame%2==0) 0 else 0xffffff }
            motion.observe(pixels,128)
        }
        assertEquals(0,motion.updates)
        val result=DemoOutcome(MediaResult.COMPLETE,motion,null)
        assertTrue(result.describe("OpenGL","glxgears",true).contains("50 frames"))
        assertTrue(result.retryGears(true,true))
        assertFalse(result.retryGears(false,true))
        assertFalse(result.retryGears(true,false))
    }

    @Test fun noFramesAndNoLinuxReplyAreSeparateOutcomes() {
        val pending=DemoOutcome(MediaResult.COMPLETE,DesktopMotion(),null)
        assertTrue(pending.describe("OpenGL","glxgears",true).contains("No desktop frames"))
        assertTrue(pending.retryGears(true,true))
        assertTrue(pending.copy(result=MediaResult.FAILED).retryGears(true,true))
        for(result in listOf(MediaResult.TIMEOUT,MediaResult.NO_REPLY,MediaResult.UNWRITABLE)) {
            assertFalse(pending.copy(result=result).retryGears(true,true))
        }
    }

    @Test fun xwaylandCopyGetsItsOwnRequestAndCompletion() {
        runBlocking {
            val directory=temp.root
            val requests=MediaRequests(directory)
            val stale=File(directory,"test-opengl-1.done")
            stale.createNewFile()
            val request=File(directory,"test-opengl-copy-1.request")
            val active=File(directory,"test-opengl-copy-1.running")
            val done=File(directory,"test-opengl-copy-1.done")
            launch {
                withTimeout(3000) { while(!request.renameTo(active)) delay(10) }
            }
            var started=false
            val outcome=withTimeout(5000) {
                requests.retryGears {
                    started=true
                    assertTrue(active.renameTo(done))
                }
            }
            assertTrue(started)
            assertEquals(MediaResult.COMPLETE,outcome)
            assertTrue(stale.isFile)
            assertFalse(done.exists())
        }
    }
}
