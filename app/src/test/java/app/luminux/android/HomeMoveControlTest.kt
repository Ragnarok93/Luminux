// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit
import org.junit.Assert.*
import org.junit.Test

class HomeMoveControlTest {
    @Test fun copyAndReadbackNeverResetTheCounter() {
        val control=HomeMoveControl()
        control.scan()
        control.scan(1024)
        control.begin()
        control.copied(entry=true)
        control.copied(1024,true)
        assertEquals(.5f,control.snapshot().fraction,0f)
        control.verified(entry=true)
        control.verified(512)
        assertEquals(.75f,control.snapshot().fraction,0f)
        assertTrue(control.cancel())
        assertFalse(control.cancel())
        assertThrows(CancellationException::class.java) { control.commit() }
    }

    @Test fun zeroByteHomeUsesEntriesAndFinalSwitchRejectsCancellation() {
        val control=HomeMoveControl()
        repeat(2) { control.scan() }
        control.begin()
        control.copied(entry=true)
        assertEquals(.25f,control.snapshot().fraction,0f)
        control.copied(entry=true)
        repeat(2) { control.verified(entry=true) }
        assertTrue(control.snapshot().fraction<1f)
        control.commit()
        assertFalse(control.cancel())
        control.cleanup()
        assertFalse(control.cancel())
        assertFalse(control.snapshot().canCancel)
    }

    @Test fun timeoutIsForInactivityAndNeverInterruptsPublication() {
        var clock=0L
        val control=HomeMoveControl { TimeUnit.SECONDS.toNanos(clock) }
        control.scan(3)
        control.begin()
        clock=88
        control.copied(1)
        clock=101
        assertFalse(control.stalled())
        clock=178
        assertTrue(control.stalled())
        control.timeout()
        assertTrue(control.timedOut)
        assertThrows(CancellationException::class.java) { control.checkpoint() }
        val completed=HomeMoveControl { clock }
        completed.commit()
        completed.timeout()
        assertFalse(completed.cancelRequested)
    }
}
