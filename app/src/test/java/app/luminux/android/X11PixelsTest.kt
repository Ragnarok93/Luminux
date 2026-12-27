// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.ByteOrder
import org.junit.Assert.*
import org.junit.Test

class X11PixelsTest {
    @Test fun firstPartialReplySeedsTheWholeNativeImageForTag64() {
        val size=Resolution.HD.standard
        val pixels=IntArray(size.width*size.height) { 0xff123456.toInt() }
        pixels[pixels.lastIndex]=0xff987654.toInt()
        val stage=X11Pixels(size)
        stage.update(pixels,12,7,13,8)
        assertTrue(stage.mapped.isDirect)
        assertEquals(ByteOrder.nativeOrder(),stage.mapped.order())
        assertEquals(pixels.size*4,stage.mapped.remaining())
        assertEquals(pixels.size,stage.damage.area)
        val first=ByteArray(4)
        stage.mapped.duplicate().get(first)
        assertArrayEquals(byteArrayOf(0x56,0x34,0x12,-1),first)
        val decoded=IntArray(pixels.size)
        readSharedFrame(64,stage.mapped.asIntBuffer(),decoded,size.width)
        assertArrayEquals(pixels,decoded)
    }

    @Test fun pixelWritesStayInsideBoundsWhileDamageRoundsOutToWholeTiles() {
        val size=Resolution.HD.standard
        val stage=X11Pixels(size)
        val black=0xff000000.toInt()
        val pixels=IntArray(size.width*size.height) { black }
        stage.update(pixels,0,0,size.width,size.height)
        // Deliberately change the source outside the rectangle as well.
        pixels.fill(-1)
        stage.update(pixels,31,31,64,33)
        val words=stage.mapped.asIntBuffer()
        fun at(x:Int,y:Int)=words[y*size.width+x]
        assertEquals(-1,at(31,31))
        assertEquals(-1,at(63,32))
        assertEquals(black,at(30,31))
        assertEquals(black,at(64,32))
        assertEquals(black,at(31,30))
        assertEquals(black,at(31,33))
        assertEquals(3L,stage.damage.rows[0])
        assertEquals(3L,stage.damage.rows[1])
        assertEquals(64*64,stage.damage.area)
        stage.update(pixels,0,32,size.width,64)
        assertEquals(size.width*32,stage.damage.area)
        assertEquals(-1,at(size.width-1,63))
        assertEquals(black,at(0,64))
    }

    @Test fun aReleasedSlotCanCatchUpFromTheLatestImageInEveryMode() {
        for(r in Resolution.entries) {
            val size=r.standard
            val stage=X11Pixels(size)
            val pixels=IntArray(size.width*size.height) { -1 }
            stage.update(pixels,0,0,size.width,size.height)
            val slot=FrameDamage(size)
            slot.clear()
            pixels[0]=0xff112233.toInt()
            stage.update(pixels,0,0,1,1)
            slot.merge(stage.damage)
            pixels[pixels.lastIndex]=0xff445566.toInt()
            stage.update(pixels,size.width-1,size.height-1,size.width,size.height)
            slot.merge(stage.damage)
            assertEquals(32*(size.height%32),stage.damage.area)
            assertEquals(1L shl (size.width/32-1),slot.rows.last())
            assertEquals(32*32+stage.damage.area,slot.area)
            val words=stage.mapped.asIntBuffer()
            assertEquals(pixels.first(),words[0])
            assertEquals(pixels.last(),words[pixels.lastIndex])
        }
    }

    @Test fun invalidBoundsCannotPartiallyOverwriteTheImage() {
        val size=Resolution.HD.standard
        val pixels=IntArray(size.width*size.height) { -1 }
        val stage=X11Pixels(size)
        stage.update(pixels,0,0,size.width,size.height)
        pixels.fill(0)
        assertThrows(IllegalArgumentException::class.java) { stage.update(pixels,0,0,1,size.height+1) }
        assertThrows(IllegalArgumentException::class.java) { stage.update(pixels,-1,1,3,4) }
        assertThrows(IllegalArgumentException::class.java) { stage.update(pixels,0,0,0,1) }
        assertThrows(IllegalArgumentException::class.java) { stage.update(IntArray(1),0,0,1,1) }
        assertEquals(-1,stage.mapped.getInt(0))
        assertEquals(pixels.size,stage.damage.area)
    }
}
