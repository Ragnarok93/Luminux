// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.graphics.Bitmap
import android.view.WindowManager
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

class DesktopLockTest {
    @Test fun unavailableOrUnconfirmedLockLeavesTheDesktopOpen() {
        val gate=DesktopLock()
        gate.confirm(Any(),true)
        assertFalse(gate.locked)
        gate.request()
        gate.confirm(checkNotNull(gate.prompt),false)
        assertFalse(gate.locked)
        assertFalse(gate.pending)
        assertNull(gate.begin())
    }

    @Test fun queuedMarkersCannotCrossAnAppSwitchOrModal() {
        val gate=DesktopLock()
        assertNull(gate.claim())
        gate.arm()
        val old=checkNotNull(gate.claim())
        assertNull(gate.claim())
        gate.pause()
        assertNull(gate.claim())
        gate.arm()
        gate.receive(old)
        assertFalse(gate.pending)
        val covered=checkNotNull(gate.claim())
        gate.disarm()
        assertNull(gate.claim())
        gate.arm()
        gate.receive(covered)
        assertFalse(gate.pending)
        gate.receive(checkNotNull(gate.claim()))
        assertTrue(gate.pending)
        gate.pause()
        assertFalse(gate.pending)
    }

    @Test fun cancelDebouncesGuestClicksWithoutBlockingManualLock() {
        var time=0L
        val gate=DesktopLock { time }
        gate.arm()
        gate.receive(checkNotNull(gate.claim()))
        val old=checkNotNull(gate.prompt)
        gate.dismiss(old)
        gate.arm()
        assertNull(gate.claim())
        gate.request()
        val current=checkNotNull(gate.prompt)
        gate.confirm(old,true)
        gate.dismiss(old)
        assertFalse(gate.locked)
        assertSame(current,gate.prompt)
        gate.dismiss(current)
        gate.arm()
        time+=1_000_000_000L
        gate.receive(checkNotNull(gate.claim()))
        assertTrue(gate.pending)
    }

    @Test fun staleCancelledAndOtherSessionResultsCannotUnlock() {
        val gate=DesktopLock()
        val other=DesktopLock()
        for(lock in listOf(gate,other)) {
            lock.request()
            lock.confirm(checkNotNull(lock.prompt),true)
        }
        val stale=checkNotNull(gate.begin())
        assertNull(gate.begin())
        gate.cancel()
        val current=checkNotNull(gate.begin())
        gate.complete(stale,true)
        gate.complete(checkNotNull(other.begin()),true)
        assertTrue(gate.locked)
        gate.complete(current,false)
        assertTrue(gate.locked)
        gate.complete(checkNotNull(gate.begin()),true)
        assertFalse(gate.locked)
        assertTrue(other.locked)
    }
}

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35], qualifiers="w412dp-h892dp-xhdpi")
class DesktopLockUiTest {
    @get:Rule val ui=createAndroidComposeRule<MainActivity>()

    @Test fun guestNeedsConsentAndReopeningTheSessionKeepsTheViewLocked() {
        val activity=ui.activity
        val folder=File(activity.filesDir,"linux-lock").apply { mkdirs() }
        val item=Installed(folder,"Debian",Mode.PROOT,0,cutefishBase.sha)
        val lease=holdSession(folder)
        lateinit var console:Console
        ui.runOnIdle {
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),folder,
                Mode.PROOT,lease=lease,wayland=true,
                environment=DesktopEnvironment.CUTEFISH,profile=DesktopProfile.DEBIAN))
            checkNotNull(console.desktop).frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
            Sessions.live[folder]=console
            Sessions.visible=console
        }
        try {
            ui.runOnIdle {
                console.desktopRequest("lock-desktop.request",checkNotNull(console.desktopLock.claim()))
                check(!console.desktopLock.locked)
            }
            ui.onNodeWithText("Android screen lock required").assertIsDisplayed()
            ui.onNodeWithText("Cancel").performClick()
            ui.runOnIdle {
                check(!console.desktopLock.pending && !console.desktopLock.locked)
                console.desktopLock.request()
            }
            ui.onNodeWithText("Android screen lock required").assertIsDisplayed()
            ui.runOnIdle {
                // Simulate the confirmed gate separately from the platform
                // credential UI, which requires a real Android device.
                console.desktopLock.confirm(checkNotNull(console.desktopLock.prompt),true)
            }
            ui.onNodeWithText("Desktop locked").assertIsDisplayed()
            ui.onNodeWithContentDescription("Minimize session").assertDoesNotExist()
            ui.runOnIdle {
                check(activity.window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE!=0)
                console.desktopRequest("bulk-files.request")
                console.desktopRequest("end-session.request")
                check(!console.bulkOpen && !console.confirmEnd)
            }
            ui.onNodeWithText("Return to desktops").performClick()
            ui.runOnIdle {
                check(Sessions.visible==null)
                Sessions.resume()
            }
            ui.onNodeWithText("Unlock desktop").assertIsDisplayed()
            ui.runOnIdle {
                val gate=console.desktopLock
                gate.complete(checkNotNull(gate.begin()),true)
            }
            ui.onNodeWithText("Desktop locked").assertDoesNotExist()
            ui.runOnIdle { check(!console.ending && lease.channel.isOpen) }
        } finally {
            ui.runOnIdle {
                Sessions.visible=null
                Sessions.live.remove(folder)
                console.stop()
            }
        }
    }
}
