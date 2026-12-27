// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.ByteBuffer
import java.nio.ByteOrder

// FrameReader decodes opaque ARGB ints. On ARM64 these are the top-down
// BGRA bytes expected by the hardware buffer writer with tag 64.
internal class X11Pixels(private val size:DesktopSize) {
    val mapped:ByteBuffer=ByteBuffer.allocateDirect(size.width*size.height*4).order(ByteOrder.nativeOrder())
    val damage=FrameDamage(size)
    private val words=mapped.asIntBuffer()
    private var initialized=false

    // Keep a complete image. HardwareFrames may need older changes when
    // a slot is reused, plus the unchanged pixels around each dirty tile.
    fun update(pixels:IntArray,left:Int,top:Int,right:Int,bottom:Int) {
        require(pixels.size==words.capacity())
        require(left>=0 && left<right && right<=size.width && top>=0 && top<bottom && bottom<=size.height)
        if(!initialized) {
            words.put(pixels)
            initialized=true
            return // FrameDamage starts fully dirty.
        }

        if(left==0 && right==size.width) {
            val offset=top*size.width
            words.position(offset)
            words.put(pixels,offset,(bottom-top)*size.width)
        } else {
            for(y in top until bottom) {
                val offset=y*size.width+left
                words.position(offset)
                words.put(pixels,offset,right-left)
            }
        }

        // The right and bottom bounds are exclusive. The widest mode has
        // 60 tile columns, so both one-past-the-last shifts fit in a Long.
        val mask=(1L shl ((right+31)/32))-(1L shl (left/32))
        damage.clear()
        damage.rows.fill(mask,top/32,(bottom+31)/32)
    }
}
