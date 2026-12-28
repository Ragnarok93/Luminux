// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.io.DataInputStream
import java.io.EOFException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.junit.Assert.*
import org.junit.Test

class WaylandCaptureTest {
    private fun packet(slot:Int,mode:Int=0,setup:Int=420,wait:Int=15600,tag:Int=64,rearm:Int=80,
                       path:Int=0,commitToReady:Int=-1):ByteArray {
        val rows=((Resolution.entries.getOrNull(mode)?.height ?: 720)+31)/32
        val bytes=ByteBuffer.allocate(20+rows*8).order(ByteOrder.LITTLE_ENDIAN)
        bytes.put(tag.toByte()).put(mode.toByte()).put(slot.toByte())
        bytes.putInt(setup).putInt(wait).putInt(rearm)
        bytes.put(path.toByte()).putInt(commitToReady)
        bytes.putLong(1L)
        return bytes.array()
    }

    @Test fun capturePathsRetainTimingAndResetDamageOnFallback() {
        val reader=WaylandCapture(Resolution.HD.standard,ByteBuffer.allocate(WaylandCapture.BYTES))
        val packets=packet(0)+packet(1,path=1,commitToReady=0)+packet(0,path=2,commitToReady=15600)+
            packet(1,path=2,commitToReady=4097)+packet(0,path=4)+packet(1,path=3)
        val input=DataInputStream(packets.inputStream())
        val paths=listOf(WaylandCapturePath.WLR_SHM,WaylandCapturePath.EXT_SHM,
            WaylandCapturePath.EXT_DMABUF,WaylandCapturePath.EXT_DMABUF,
            WaylandCapturePath.EXT_FALLBACK,WaylandCapturePath.WLR_FALLBACK)
        val times=listOf(-1,0,15600,4097,-1,-1)
        for(i in paths.indices) {
            reader.read(input)
            assertEquals(paths[i],reader.path)
            assertEquals(times[i],reader.commitToReadyUs)
            assertEquals(if(i==3) 32*32 else 1280*720,reader.damage.area)
            assertEquals(10+i%2,reader.releaseCode())
        }
        assertEquals(-1,input.read())
    }

    @Test fun cutefishUsesPathFiveAndMaintainsSlotOrderWhenLabwcTakesOver() {
        val reader=WaylandCapture(Resolution.FULL_HD.standard,ByteBuffer.allocate(WaylandCapture.BYTES))
        val input=DataInputStream((packet(0,2,path=5)+packet(1,2,path=5)+
            packet(0,2,path=3)+packet(1,2,path=3)+packet(0,0,path=3)).inputStream())
        val area=listOf(1920*1080,1024,1920*1080,1024,1280*720)
        for(i in area.indices) {
            reader.read(input)
            assertEquals(if(i<2) WaylandCapturePath.CUTEFISH_DIRECT else WaylandCapturePath.WLR_FALLBACK,reader.path)
            assertEquals(area[i],reader.damage.area)
            assertEquals(10+i%2,reader.releaseCode())
        }
        assertEquals(-1,input.read())
    }

    @Test fun framesAlternateAtFixedOffsetsAndPreservePreviousViewAcrossResizes() {
        val memory=ByteBuffer.allocate(WaylandCapture.BYTES).order(ByteOrder.LITTLE_ENDIAN)
        memory.putInt(0,0x123456)
        memory.putInt(WaylandCapture.SLOT_BYTES,0xabcdee)
        val reader=WaylandCapture(Resolution.HD.standard,memory.asReadOnlyBuffer())
        val packets=packet(0)+packet(1,2)+packet(0,2)+packet(1,1,wait=Int.MAX_VALUE)
        val input=DataInputStream(packets.inputStream())
        reader.read(input)
        val first=reader.mapped
        assertEquals(1280*720*4,first.capacity())
        assertEquals(0x123456,reader.words[0])
        assertEquals(420,reader.setupUs)
        assertEquals(15600,reader.captureUs)
        assertEquals(80,reader.rearmUs)
        assertEquals(10,reader.releaseCode())
        reader.read(input)
        assertEquals(1920*1080,reader.damage.area)
        assertEquals(1920*1080*4,reader.mapped.capacity())
        assertEquals(0xabcdee,reader.words[0])
        assertEquals(0x123456,first.getInt(0))
        assertEquals(11,reader.releaseCode())
        reader.read(input)
        assertEquals(0x123456,reader.words[0])
        assertEquals(32*32,reader.damage.area)
        assertEquals(10,reader.releaseCode())
        reader.read(input)
        assertEquals(0xabcdee,reader.words[0])
        assertEquals(1600*900,reader.damage.area)
        assertEquals(Int.MAX_VALUE,reader.captureUs)
        assertEquals(11,reader.releaseCode())
        assertEquals(-1,input.read())
    }

    @Test fun eachSlotCanBeReturnedExactlyOnceAfterReceipt() {
        val reader=WaylandCapture(Resolution.HD.standard,ByteBuffer.allocate(WaylandCapture.BYTES))
        val input=DataInputStream((packet(0)+packet(1)).inputStream())
        assertThrows(IllegalStateException::class.java) { reader.releaseCode() }
        reader.read(input)
        assertThrows(IllegalStateException::class.java) { reader.read(input) }
        assertEquals(10,reader.releaseCode())
        assertThrows(IllegalStateException::class.java) { reader.releaseCode() }
        reader.read(input)
        assertEquals(11,reader.releaseCode())
    }

    @Test fun rejectOutOfOrderFramesBadTimingsAndTruncatedDamage() {
        val memory=ByteBuffer.allocate(WaylandCapture.BYTES)
        fun read(bytes:ByteArray) {
            val reader=WaylandCapture(Resolution.HD.standard,memory)
            val input=DataInputStream((packet(0)+bytes).inputStream())
            reader.read(input)
            reader.releaseCode()
            reader.read(input)
        }
        for(bad in listOf(packet(0),packet(2),packet(1,3),packet(1,setup=-1),packet(1,wait=-1),
            packet(1,tag=68),packet(1,rearm=-1),packet(1,path=6),packet(1,path=255),
            packet(1,commitToReady=-2),packet(1,commitToReady=15601))) {
            assertThrows(IllegalArgumentException::class.java) { read(bad) }
        }
        for(length in listOf(12,19,20,packet(1).size-1))
            assertThrows(EOFException::class.java) { read(packet(1).copyOf(length)) }
        assertThrows(IllegalArgumentException::class.java) {
            WaylandCapture(Resolution.HD.standard,ByteBuffer.allocate(WaylandCapture.SLOT_BYTES))
        }
    }
}
