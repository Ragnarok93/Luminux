// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.io.IOException
import java.io.RandomAccessFile
import java.nio.channels.FileChannel
import java.util.Random
import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class HomeStagingTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun stagingRequiresACompletedScanAndRoomForDataAndMetadata() {
        val control=HomeMoveControl()
        assertFalse(canStageHome(control.snapshot(),Long.MAX_VALUE))
        control.scan() // directory
        control.scan(8193)
        assertFalse(canStageHome(control.snapshot(),Long.MAX_VALUE))
        control.begin()
        val required=CACHE_RESERVE_BYTES+64L*1024*1024+2L*8193+2L*16384
        assertTrue(canStageHome(control.snapshot(),required))
        assertFalse(canStageHome(control.snapshot(),required-1))

        val empty=HomeMoveControl()
        empty.scan()
        empty.begin()
        assertFalse(canStageHome(empty.snapshot(),Long.MAX_VALUE))
    }

    @Test fun oversizedHomeCannotWrapTheSpaceEstimate() {
        val control=HomeMoveControl()
        control.scan(Long.MAX_VALUE)
        control.begin()
        assertFalse(canStageHome(control.snapshot(),Long.MAX_VALUE))
        assertFalse(canStageHome(control.snapshot().copy(total=1,entries=Long.MAX_VALUE),Long.MAX_VALUE))
    }

    @Test fun scratchHasNoDirectoryEntryAndClosesOnFailure() {
        val directory=temp.newFolder()
        lateinit var handle:FileChannel
        val failure=IOException("interrupted transfer")
        assertSame(failure,assertThrows(IOException::class.java) {
            withHomeScratch(directory) { scratch ->
                handle=scratch.channel
                assertTrue(directory.list()!!.isEmpty())
                scratch.write(42)
                throw failure
            }
        })
        assertFalse(handle.isOpen)
        assertTrue(directory.list()!!.isEmpty())
    }

    private fun staged(bytes:Long)=HomeMoveControl().apply {
        scan(bytes)
        begin()
        stageLocally()
        copied(bytes,true)
    }

    @Test fun sequentialWriteStartsAtZeroAndCountsEncryptedBytesSeparately() {
        val data=ByteArray(16*1024*1024+37).also { Random(17).nextBytes(it) }
        val control=staged(900_000)
        val destination=temp.newFile()
        withHomeScratch(temp.newFolder()) { scratch ->
            scratch.write(data) // Leave the staging descriptor at EOF.
            RandomAccessFile(destination,"rw").use { output ->
                output.seek(17) // A nonzero offset does not extend an empty file.
                writeHomeVolume(scratch.channel,output.channel,control)
            }
        }
        assertArrayEquals(data,destination.readBytes())
        val status=control.snapshot()
        assertEquals(MoveStep.SYNC,status.step)
        assertEquals(data.size.toLong(),status.volumeBytes)
        assertEquals(status.volumeBytes,status.written)
        assertEquals(900_000L,status.copied)
        assertEquals(0L,status.verified)
        assertEquals(2f/3f,status.fraction,.00001f)
    }

    @Test fun cancellationBeforeWriteLeavesNewDestinationEmpty() {
        val control=staged(1)
        assertTrue(control.cancel())
        withHomeScratch(temp.newFolder()) { scratch ->
            scratch.write(42)
            RandomAccessFile(temp.newFile(),"rw").use { output ->
                assertThrows(CancellationException::class.java) {
                    writeHomeVolume(scratch.channel,output.channel,control)
                }
                assertEquals(0L,output.length())
                assertEquals(0L,control.snapshot().written)
            }
        }
    }

    @Test fun emptySourceAndNonemptyDestinationAreRejectedWithoutWriting() {
        val destination=temp.newFile()
        withHomeScratch(temp.newFolder()) { scratch ->
            RandomAccessFile(destination,"rw").use { output ->
                assertThrows(IllegalStateException::class.java) {
                    writeHomeVolume(scratch.channel,output.channel,staged(1))
                }
                assertEquals(0L,output.length())
                scratch.write(42)
                output.write(17)
                assertThrows(IllegalStateException::class.java) {
                    writeHomeVolume(scratch.channel,output.channel,staged(1))
                }
            }
        }
        assertArrayEquals(byteArrayOf(17),destination.readBytes())
    }
}
