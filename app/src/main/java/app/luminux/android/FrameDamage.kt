// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.ByteBuffer
import java.nio.ByteOrder

// Android chooses a fixed packet length from the negotiated desktop geometry.
// One bit per 32x32 tile. All supported widths are multiples of 32.
internal class FrameDamage(private val size:DesktopSize) {
    private val full=(1L shl (size.width/32))-1
    val rows=LongArray((size.height+31)/32) { full }
    val area:Int get() {
        var pixels=0
        for(i in rows.indices)
            pixels+=java.lang.Long.bitCount(rows[i])*32*minOf(32,size.height-i*32)
        return pixels
    }
    fun clear()=rows.fill(0L)
    fun merge(change:FrameDamage) {
        require(change.size==size)
        for(i in rows.indices) rows[i]=rows[i] or change.rows[i]
    }

    // The input buffer may contain a complete image even when the guest has
    // no usable damage. Refresh all slots on format or orientation changes.
    class Reader(size:DesktopSize) {
        val damage=FrameDamage(size)
        val packet=ByteArray(damage.rows.size*8)
        private val input=ByteBuffer.wrap(packet).order(ByteOrder.LITTLE_ENDIAN).asLongBuffer()
        private var previous=0
        fun accept(tag:Int) {
            require(tag in 64..67)
            val rows=damage.rows
            input.rewind()
            input.get(rows)
            if(previous!=tag || tag and 1!=0 || rows.all { it==0L } ||
                rows.any { it<0L || it>damage.full }) rows.fill(damage.full)
            previous=tag
        }
    }
}
