// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.EOFException
import java.nio.ByteBuffer
import org.junit.Assert.*
import org.junit.Test

class X11StreamTest {
    private val size=Resolution.FULL_HD.standard

    // LocalSocket can see the entire destination array even on a short read.
    // Split the payload inside a pixel as well as between scanlines.
    private class Fragments(wire:ByteArray):ByteArrayInputStream(wire) {
        var largestArray=0
        override fun read(dst:ByteArray,off:Int,len:Int):Int {
            largestArray=maxOf(largestArray,dst.size)
            return super.read(dst,off,minOf(len,4093))
        }
    }

    private fun reader(input:Fragments)=
        FrameReader(DataInputStream(input),DataOutputStream(ByteArrayOutputStream()),size)

    private fun ByteBuffer.reply(count:Int) {
        putShort(0)
        putShort(count.toShort())
    }

    private fun ByteBuffer.rect(x:Int,y:Int,w:Int,h:Int,encoding:Int=0) {
        putShort(x.toShort());putShort(y.toShort())
        putShort(w.toShort());putShort(h.toShort())
        putInt(encoding)
    }

    private fun updateStream():ByteArray {
        val wire=ByteBuffer.allocate(4*size.width*size.height+320_000)
        with(wire) {
            reply(1)
            rect(0,0,size.width,size.height)
            // RFB headers are big endian. The selected pixel format is BGRX.
            for(i in 0 until size.width*size.height) putInt(Integer.reverseBytes(i))
            reply(4)
            rect(31,11,67,1069)
            repeat(1069) { row ->
                repeat(67) { col -> putInt(Integer.reverseBytes(0x5a440000+row*67+col)) }
            }
            rect(0,0,1,1,-239)
            putInt(0x33221100);put(0x80.toByte())
            rect(777,888,0,1)
            rect(1917,1079,3,1)
            repeat(3) { putInt(Integer.reverseBytes(0x987650+it)) }
            reply(1)
            rect(1919,1079,1,1)
            putInt(0x12345678)
        }
        return wire.array().copyOf(wire.position())
    }

    @Test fun fragmentedFullAndPartialRepliesMatchAcrossBothViewers() {
        val wire=updateStream()
        for(direct in listOf(false,true)) {
            val input=Fragments(wire)
            val reader=reader(input)
            reader.measurePayload=true
            val stage=if(direct) X11Pixels(size) else null
            val pixels=IntArray(size.width*size.height)
            val expected=IntArray(pixels.size) { 0xff000000.toInt() or it }
            fun receive(count:Int,area:Int) {
                if(stage==null) assertTrue(reader.receive(pixels)) else {
                    assertTrue(reader.receive(stage))
                    stage.decode(pixels)
                }
                assertTrue(reader.pixelUpdate)
                assertEquals(count,reader.rectangles)
                assertEquals(area*4,reader.payloadBytes)
                assertTrue(reader.payloadReadNs>=0 && reader.unpackNs>=0)
                assertTrue(reader.payloadReadNs+reader.unpackNs<=System.nanoTime()-reader.firstByteNs)
                assertArrayEquals(expected,pixels)
            }
            receive(1,pixels.size)
            if(stage!=null) assertEquals(pixels.size,stage.damage.area)

            for(row in 0 until 1069) for(col in 0 until 67)
                expected[(row+11)*size.width+31+col]=0xff440000.toInt()+row*67+col
            repeat(3) { expected[expected.size-3+it]=0xff987650.toInt()+it }
            receive(2,67*1069+3)
            assertEquals(0xff112233.toInt(),checkNotNull(reader.cursor).pixels.single())
            if(stage!=null) {
                // Only columns 0..3 and the bottom-right tile are dirty.
                val rows=LongArray(34) { 15L }
                rows[33]=15L or (1L shl 59)
                assertArrayEquals(rows,stage.damage.rows)
            }

            expected[expected.lastIndex]=0xff563412.toInt()
            receive(1,1)
            if(stage!=null) assertEquals(32*24,stage.damage.area)
            assertEquals(0,input.available())
            assertTrue("Largest read array: ${input.largestArray}",input.largestArray in 1..128*1024)
        }
    }

    @Test fun firstPartialReplyInitializesAllTilesAndOpaqueBackground() {
        val wire=ByteBuffer.allocate(20)
        wire.reply(1)
        wire.rect(1919,1079,1,1)
        wire.putInt(0x01020304)
        val stage=X11Pixels(size)
        assertTrue(reader(Fragments(wire.array())).receive(stage))
        val pixels=IntArray(size.width*size.height)
        stage.decode(pixels)
        assertEquals(pixels.size,stage.damage.area)
        assertEquals(0xff000000.toInt(),pixels.first())
        assertEquals(0xff030201.toInt(),pixels.last())
        val bitmapPixels=IntArray(pixels.size)
        assertTrue(reader(Fragments(wire.array())).receive(bitmapPixels))
        assertArrayEquals(pixels,bitmapPixels)
    }

    @Test fun truncatedLastStripeFailsInBothViewers() {
        val wire=ByteBuffer.allocate(16+1920*19*4-1)
        wire.reply(1)
        wire.rect(0,1061,1920,19)
        val pixels=IntArray(size.width*size.height)
        assertThrows(EOFException::class.java) { reader(Fragments(wire.array())).receive(pixels) }
        val stage=X11Pixels(size)
        assertThrows(EOFException::class.java) { reader(Fragments(wire.array())).receive(stage) }
    }
}
