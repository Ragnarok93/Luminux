// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit

internal const val HOME_MOVE_PAUSED="The last Home move was interrupted. You can keep the current location or restart the move."
internal const val HOME_NO_SPACE="There isn’t enough space for Home on the destination. Free space or choose another location."
internal const val HOME_TIMEOUT="Android’s background transfer time limit was reached. Home stayed in its original location."
internal const val HOME_IDLE_SECONDS=90L
internal const val HOME_CANCELLED="Move cancelled. Home stayed in its original location."

internal enum class MoveStage { SCAN, COPY, VERIFY, COMMIT, CLEANUP, CANCELLING }
// Only fixed labels can reach the status screen or the persisted failure.
internal enum class MoveStep(val label:String) {
    WAIT("Waiting for the previous transfer"),
    PREPARE("Preparing Home"),
    SCAN("Checking files"),
    FOLDER("Checking the selected folder"),
    CREATE("Creating the encrypted Home file"),
    OPEN("Opening the encrypted Home file"),
    ROOT("Waiting for the root helper"),
    MOUNT("Mounting the private filesystem"),
    SPACE("Checking available space"),
    COPY("Copying Home"),
    WRITE("Writing the encrypted file to the drive"),
    SYNC("Syncing the encrypted file"),
    RELEASE("Closing the private filesystem"),
    VERIFY("Verifying Home")
}
internal data class MoveSnapshot(
    val stage:MoveStage, val total:Long, val entries:Long,
    val copied:Long, val verified:Long, val copiedEntries:Long, val verifiedEntries:Long,
    val idleSeconds:Long, val canCancel:Boolean, val timedOut:Boolean,
    val step:MoveStep, val staged:Boolean, val written:Long, val volumeBytes:Long
) {
    // Both passes count toward progress. Empty files and directory-only
    // trees still make progress. Publication must finish before success.
    val fraction:Float get() {
        val ratio=when {
            total>0 -> (copied.toDouble()+verified)/(2.0*total)
            entries>0 -> (copiedEntries.toDouble()+verifiedEntries)/(2.0*entries)
            else -> 0.0
        }
        val progress=if(staged) (2*ratio+written.toDouble()/volumeBytes.coerceAtLeast(1))/3 else ratio
        return progress.toFloat().coerceIn(0f,.99f)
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
    private var operation=MoveStep.PREPARE
    private var staged=false
    private var written=0L
    private var volumeBytes=0L
    private var failure=HOME_TIMEOUT
    private var lastActivity=clock()
    @Volatile var cancelRequested=false
        private set
    @Volatile var timedOut=false
        private set
    private fun cancellable()=phase==MoveStage.SCAN || phase==MoveStage.COPY || phase==MoveStage.VERIFY
    private fun idle()=TimeUnit.NANOSECONDS.toSeconds(clock()-lastActivity).coerceAtLeast(0L)
    @Synchronized fun stalled()=cancellable() && operation!=MoveStep.WAIT && idle()>=HOME_IDLE_SECONDS
    // Recheck and cancel under the same lock as the worker's checkpoints.
    @Synchronized fun timeoutIfStalled():Boolean {
        if(!stalled()) return false
        failure="No progress for $HOME_IDLE_SECONDS seconds during “${operation.label}”. Home stayed in its original location."
        timeout()
        return true
    }
    @Synchronized fun timeoutMessage()=failure
    @Synchronized fun snapshot()=MoveSnapshot(phase,total,entries,copied,verified,copiedEntries,
        verifiedEntries,idle(),cancellable(),timedOut,operation,staged,written,volumeBytes)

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
        if(cancelRequested) throw CancellationException(if(timedOut) failure else HOME_CANCELLED)
        lastActivity=clock()
    }
    @Synchronized fun step(next:MoveStep) {
        checkpoint()
        operation=next
    }
    // A cancelled mount still owes the broker a release. Never throw here.
    @Synchronized fun releasing() {
        if(cancellable()) step(MoveStep.RELEASE)
    }
    @Synchronized fun stageLocally() {
        checkpoint()
        staged=true
    }
    @Synchronized fun writing(size:Long) {
        step(MoveStep.WRITE)
        require(staged && size>0)
        volumeBytes=size
    }
    @Synchronized fun wrote(bytes:Int) {
        checkpoint()
        require(bytes>0 && bytes<=volumeBytes-written)
        written+=bytes
    }
    @Synchronized fun scan(bytes:Long=0) {
        checkpoint()
        operation=MoveStep.SCAN
        require(bytes>=0)
        total=Math.addExact(total,bytes)
        entries++
    }
    @Synchronized fun begin() {
        checkpoint()
        operation=MoveStep.COPY
        phase=MoveStage.COPY
    }
    @Synchronized fun copied(bytes:Long=0,entry:Boolean=false) {
        checkpoint()
        copied+=bytes
        if(entry) copiedEntries++
    }
    @Synchronized fun verified(bytes:Long=0,entry:Boolean=false) {
        checkpoint()
        if(copiedEntries>=entries) {
            phase=MoveStage.VERIFY
            operation=MoveStep.VERIFY
        }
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
