// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit

internal const val HOME_MOVE_PAUSED="The last Home move was interrupted. You can keep the current location or restart the move."
internal const val HOME_NO_SPACE="There isn’t enough space for Home on the destination. Free space or choose another location."
internal const val HOME_TIMEOUT="The drive stopped responding. Reconnect it and retry the move."
internal const val HOME_CANCELLED="Move cancelled. Home stayed in its original location."

internal enum class MoveStage { SCAN, COPY, VERIFY, COMMIT, CLEANUP, CANCELLING }
internal data class MoveSnapshot(
    val stage:MoveStage, val total:Long, val entries:Long,
    val copied:Long, val verified:Long, val copiedEntries:Long, val verifiedEntries:Long,
    val idleSeconds:Long, val canCancel:Boolean, val timedOut:Boolean
) {
    // Both passes count toward progress. Empty files and directory-only
    // trees still make progress. Publication must finish before success.
    val fraction:Float get() {
        val ratio=when {
            total>0 -> (copied.toDouble()+verified)/(2.0*total)
            entries>0 -> (copiedEntries.toDouble()+verifiedEntries)/(2.0*entries)
            else -> 0.0
        }
        return ratio.toFloat().coerceIn(0f,.99f)
    }
}

// One worker writes counters. UI and notification sample snapshots rather
// than enqueueing a recomposition for every file or FUSE write.
internal class HomeMoveControl(private val clock:()->Long=System::nanoTime) {
    private val provider=lazy { android.os.CancellationSignal() }
    val signal get()=provider.value
    // Run on an I/O thread. A provider cancellation may cross Binder.
    fun cancelProvider() { if(provider.isInitialized()) provider.value.cancel() }
    private var total=0L
    private var entries=0L
    private var copied=0L
    private var verified=0L
    private var copiedEntries=0L
    private var verifiedEntries=0L
    private var phase=MoveStage.SCAN
    private var lastActivity=clock()
    @Volatile var cancelRequested=false
        private set
    @Volatile var timedOut=false
        private set
    private fun cancellable()=phase==MoveStage.SCAN || phase==MoveStage.COPY || phase==MoveStage.VERIFY
    private fun idle()=TimeUnit.NANOSECONDS.toSeconds(clock()-lastActivity).coerceAtLeast(0L)
    @Synchronized fun stalled()=cancellable() && idle()>=90
    @Synchronized fun snapshot()=MoveSnapshot(phase,total,entries,copied,verified,copiedEntries,
        verifiedEntries,idle(),cancellable(),timedOut)

    @Synchronized fun cancel():Boolean {
        if(!cancellable()) return false
        phase=MoveStage.CANCELLING
        cancelRequested=true
        return true
    }
    @Synchronized fun timeout() {
        if(cancellable()) {
            timedOut=true
            cancel()
        }
    }
    @Synchronized fun checkpoint() {
        if(cancelRequested) throw CancellationException(if(timedOut) HOME_TIMEOUT else HOME_CANCELLED)
        lastActivity=clock()
    }
    @Synchronized fun scan(bytes:Long=0) {
        checkpoint()
        require(bytes>=0)
        total=Math.addExact(total,bytes)
        entries++
    }
    @Synchronized fun begin() {
        checkpoint()
        phase=MoveStage.COPY
    }
    @Synchronized fun copied(bytes:Long=0,entry:Boolean=false) {
        checkpoint()
        copied+=bytes
        if(entry) copiedEntries++
    }
    @Synchronized fun verified(bytes:Long=0,entry:Boolean=false) {
        checkpoint()
        if(copiedEntries>=entries) phase=MoveStage.VERIFY
        verified+=bytes
        if(entry) verifiedEntries++
    }

    // Cancellation and the point of no return share a lock. Once commit
    // wins, don't interrupt the rename, preference commit or retirement.
    @Synchronized fun commit() {
        checkpoint()
        phase=MoveStage.COMMIT
    }
    @Synchronized fun cleanup() {
        if(!cancelRequested) phase=MoveStage.CLEANUP
    }
}
