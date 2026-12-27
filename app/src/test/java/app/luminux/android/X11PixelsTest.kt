// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.ByteOrder
import org.junit.Assert.*
import org.junit.Test

class X11PixelsTest {
    @Test fun firstPartialReplySeedsTheWholeNativeImageForTag64() {
        val size=Resolution.HD.standard
        val stage=X11Pixels(size)
        stage.beginUpdate()
        stage.put(byteArrayOf(0x56,0x34,0x12,0x28),12,7,1,1)
        stage.put(byteArrayOf(0x54,0x76,0x98.toByte(),0),size.width-1,size.height-1,1,1)
        assertTrue(stage.mapped.isDirect)
        assertEquals(ByteOrder.nativeOrder(),stage.mapped.order())
        assertEquals(size.width*size.height*4,stage.mapped.remaining())
        assertEquals(size.width*size.height,stage.damage.area)
        assertEquals(0x28123456,stage.words[7*size.width+12])
        val decoded=IntArray(size.width*size.height)
        stage.decode(decoded)
        assertEquals(0xff000000.toInt(),decoded.first())
        assertEquals(0xff123456.toInt(),decoded[7*size.width+12])
        assertEquals(0xff987654.toInt(),decoded.last())
    }

    @Test fun pixelWritesStayInsideBoundsWhileDamageRoundsOutToWholeTiles() {
        val size=Resolution.HD.standard
        val stage=X11Pixels(size)
        stage.beginUpdate()
        stage.put(ByteArray(4),0,0,1,1)
        val bytes=ByteArray(size.width*32*4) { -1 }
        stage.beginUpdate()
        stage.put(bytes,31,31,33,2)
        fun at(x:Int,y:Int)=stage.words[y*size.width+x]
        assertEquals(-1,at(31,31))
        assertEquals(-1,at(63,32))
        assertEquals(0,at(30,31))
        assertEquals(0,at(64,32))
        assertEquals(0,at(31,30))
        assertEquals(0,at(31,33))
        assertEquals(3L,stage.damage.rows[0])
        assertEquals(3L,stage.damage.rows[1])
        assertEquals(64*64,stage.damage.area)
        stage.beginUpdate()
        stage.put(bytes,0,32,size.width,32)
        assertEquals(size.width*32,stage.damage.area)
        assertEquals(-1,at(size.width-1,63))
        assertEquals(0,at(0,64))
    }

    @Test fun aReleasedSlotCanCatchUpFromTheLatestImageInEveryMode() {
        for(r in Resolution.entries) {
            val size=r.standard
            val stage=X11Pixels(size)
            stage.beginUpdate()
            stage.put(ByteArray(4),0,0,1,1)
            val slot=FrameDamage(size)
            slot.clear()
            stage.beginUpdate()
            stage.put(byteArrayOf(0x33,0x22,0x11,-1),0,0,1,1)
            slot.merge(stage.damage)
            stage.beginUpdate()
            stage.put(byteArrayOf(0x66,0x55,0x44,-1),size.width-1,size.height-1,1,1)
            slot.merge(stage.damage)
            assertEquals(32*(size.height%32),stage.damage.area)
            assertEquals(1L shl (size.width/32-1),slot.rows.last())
            assertEquals(32*32+stage.damage.area,slot.area)
            assertEquals(0xff112233.toInt(),stage.words[0])
            assertEquals(0xff445566.toInt(),stage.words[size.width*size.height-1])
        }
    }

    @Test fun invalidBoundsCannotPartiallyOverwriteTheImage() {
        val size=Resolution.HD.standard
        val stage=X11Pixels(size)
        stage.beginUpdate()
        stage.put(ByteArray(4) { -1 },0,0,1,1)
        val bytes=ByteArray(64)
        assertThrows(IllegalArgumentException::class.java) { stage.put(bytes,0,size.height-1,1,2) }
        assertThrows(IllegalArgumentException::class.java) { stage.put(bytes,-1,1,3,4) }
        assertThrows(IllegalArgumentException::class.java) { stage.put(bytes,0,0,0,1) }
        assertThrows(IllegalArgumentException::class.java) { stage.put(bytes,0,0,Int.MAX_VALUE,1) }
        assertThrows(IllegalArgumentException::class.java) { stage.put(ByteArray(7),0,0,1,2) }
        assertEquals(-1,stage.mapped.getInt(0))
        assertEquals(size.width*size.height,stage.damage.area)
    }
}
