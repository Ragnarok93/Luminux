// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.ByteBuffer
import java.nio.ByteOrder

// The negotiated RFB format is top-down BGRX. Tag 64's native writer
// supplies opaque alpha, so direct frames need no per-pixel JVM conversion.
internal class X11Pixels(private val size:DesktopSize) {
    val mapped:ByteBuffer=ByteBuffer.allocateDirect(size.width*size.height*4).order(ByteOrder.nativeOrder())
    val damage=FrameDamage(size)
    val words=mapped.asIntBuffer()
    private val writer=mapped.duplicate()
    private var initialized=false

    // The new buffer is zeroed and all tiles start dirty. Never clear the
    // union between rectangles of a reply or on cursor-only messages.
    fun beginUpdate() {
        if(initialized) damage.clear()
        initialized=true
    }

    // Keep unchanged pixels for slots that missed an earlier generation.
    fun put(bytes:ByteArray,x:Int,y:Int,w:Int,h:Int) {
        require(x in 0 until size.width && y in 0 until size.height)
        require(w in 1..size.width-x && h in 1..size.height-y && bytes.size>=w*h*4)
        if(w==size.width) {
            writer.position(y*w*4)
            writer.put(bytes,0,w*h*4)
        } else {
            for(row in 0 until h) {
                writer.position(((row+y)*size.width+x)*4)
                writer.put(bytes,row*w*4,w*4)
            }
        }

        // The widest supported frame has 60 columns of 32-pixel tiles.
        val mask=(1L shl ((x+w+31)/32))-(1L shl (x/32))
        val rows=damage.rows
        for(i in y/32 until (y+h+31)/32) rows[i]=rows[i] or mask
    }

    fun decode(pixels:IntArray)=readSharedFrame(64,words,pixels,size.width)
}
