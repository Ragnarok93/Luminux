// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class DockingTest {
    @Test fun autoStartOnlyForTheSavedInstallationAndExplicitMode() {
        val app=RuntimeEnvironment.getApplication()
        val prefs=app.getSharedPreferences("dock-test",Context.MODE_PRIVATE)
        val id="linux-dock"
        val guest=Installed(File(app.filesDir,id),"Linux",Mode.CHROOT,0,"")
        assertNull(dockOptions(guest,prefs,120))
        prefs.edit().putString(DOCK_SYSTEM,id).putString("resolution-"+id,Resolution.FULL_HD.name)
            .putBoolean("wayland-"+id,true).putBoolean("gpu-"+id,true).apply()
        assertNull(dockOptions(guest,prefs,120))
        prefs.edit().putString(DOCK_MODE,Mode.PROOT.name).apply()
        val options=checkNotNull(dockOptions(guest,prefs,120))
        assertEquals(Mode.PROOT,options.mode)
        assertEquals(Resolution.FULL_HD.standard,options.resolution)
        assertEquals(120,options.refresh)
        assertTrue(options.wayland && options.gpu)
        assertNull(dockOptions(guest.copy(folder=File(app.filesDir,"other")),prefs,120))
        prefs.edit().putString(DOCK_MODE,Mode.CHROOT.name).apply()
        assertNull(dockOptions(guest.copy(mode=Mode.PROOT),prefs,120))
        assertEquals(Mode.CHROOT,dockOptions(guest,prefs,120)?.mode)
    }

    @Test fun outputLossImmediatelyRestoresThePhoneWithoutLosingThePreference() {
        assertEquals(OutputRoute.PHONE,DockState(false).route)
        val dock=DockState(true)
        assertEquals(OutputRoute.BOTH,dock.route)
        dock.choose(OutputRoute.MONITOR)
        assertFalse(phoneRequired(dock.route,true))
        assertTrue(phoneRequired(dock.route,false))
        assertFalse(phoneRequired(dock.route,true))
        dock.failed=true
        dock.choose(OutputRoute.MONITOR)
        assertEquals(1,dock.retry)
        assertFalse(dock.failed)
        dock.choose(OutputRoute.BOTH)
        assertTrue(phoneRequired(dock.route,true))
    }
}
