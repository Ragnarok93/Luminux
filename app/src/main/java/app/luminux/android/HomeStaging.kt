// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.channels.FileChannel

// Only a scanned, local source has a known size before the first mount.
// Budget for bbolt growth and small-file overhead without requiring a
// second copy on phones with limited space. Otherwise stream as usual.
internal fun canStageHome(snapshot:MoveSnapshot,free:Long):Boolean {
    if(snapshot.stage!=MoveStage.COPY || snapshot.total<=0 || snapshot.entries<=0 ||
        free<=CACHE_RESERVE_BYTES+64L*1024*1024) return false
    val budget=free-CACHE_RESERVE_BYTES-64L*1024*1024
    val perEntry=16384L
    return snapshot.entries<=budget/perEntry &&
        snapshot.total<=(budget-snapshot.entries*perEntry)/2
}

// No persistent mirror or new recovery file. Even process death releases
// the unlinked encrypted scratch file when the last broker handle closes.
internal fun <T> withHomeScratch(directory:File,block:(RandomAccessFile)->T):T {
    val path=File.createTempFile("home-", ".tmp",directory)
    try {
        RandomAccessFile(path,"rw").use { file ->
            check(path.delete())
            return block(file)
        }
    } finally {
        if(path.exists()) path.delete()
    }
}

// Run only after the private staging mount has synced and exited. The
// caller must close the document and verify through a fresh external mount.
internal fun writeHomeVolume(input:FileChannel,output:FileChannel,control:HomeMoveControl) {
    val length=input.size()
    check(length>0 && output.size()==0L)
    control.writing(length)
    input.position(0)
    output.position(0)
    val buffer=ByteBuffer.allocateDirect(256*1024)
    var remaining=length
    var pending=0
    while(remaining>0) {
        control.checkpoint()
        buffer.clear()
        buffer.limit(minOf(remaining,buffer.capacity().toLong()).toInt())
        val count=input.read(buffer)
        check(count>0)
        buffer.flip()
        while(buffer.hasRemaining()) {
            control.checkpoint()
            val written=output.write(buffer)
            check(written>0)
            control.wrote(written)
        }
        remaining-=count
        // Avoid leaving an entire multi-GB write for the final sync.
        pending+=count
        if(pending>=16*1024*1024 && remaining>0) {
            control.step(MoveStep.SYNC)
            output.force(false)
            control.step(MoveStep.WRITE)
            pending=0
        }
    }
    control.step(MoveStep.SYNC)
    output.force(true)
    control.checkpoint()
    check(input.size()==length && output.size()==length)
}
