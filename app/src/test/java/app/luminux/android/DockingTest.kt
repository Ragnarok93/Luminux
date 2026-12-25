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
    @Test fun failedVulkanOutputCannotReconnectBehindItsFallback() {
        val app=RuntimeEnvironment.getApplication()
        var attempts=0
        val context=object:android.content.ContextWrapper(app) {
            override fun getApplicationContext():Context=this
            override fun bindService(service:android.content.Intent,conn:android.content.ServiceConnection,flags:Int):Boolean {
                attempts++
                return false
            }
        }
        val link=DesktopLink(File(app.filesDir,"screen"),Resolution.HD.standard,SYSTEM)
        var failures=0
        val view=VulkanView(context,link,true,{}) { failures++ }
        repeat(2) {
            val surface=android.graphics.SurfaceTexture(false)
            try {
                view.onSurfaceTextureAvailable(surface,1280,720)
                view.onSurfaceTextureDestroyed(surface)
            } finally {
                surface.release()
            }
        }
        assertEquals(1,attempts)
        assertEquals(1,failures)
        assertTrue(link.monitor.orEmpty().contains("Using Android default"))
    }

    @Test fun autoStartOnlyForTheSavedInstallationAndExplicitMode() {
        val app=RuntimeEnvironment.getApplication()
        val prefs=app.getSharedPreferences("dock-test",Context.MODE_PRIVATE)
        val id="linux-dock"
        val guest=Installed(File(app.filesDir,id),"Linux",Mode.CHROOT,0,images.first().sha)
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

    @Test fun desktopCompatibilityFollowsTheChosenImageAndSession() {
        val app=RuntimeEnvironment.getApplication()
        val prefs=app.getSharedPreferences("dock-profile-test",Context.MODE_PRIVATE)
        val id="linux-profile"
        val guest=Installed(File(app.filesDir,id),"Ubuntu",Mode.PROOT,0,images[2].sha)
        prefs.edit().putString(DOCK_SYSTEM,id).putString(DOCK_MODE,Mode.PROOT.name)
            .putString("resolution-$id",Resolution.HD.name).putBoolean("wayland-$id",true)
            .putBoolean("gpu-$id",true).putString("dock-environment-$id","XFCE")
            .putString("dock-profile-$id","UBUNTU").apply()
        val plan=checkNotNull(dockOptions(guest,prefs,90))
        assertEquals(DesktopEnvironment.XFCE,plan.environment)
        assertTrue(plan.gpu)
        assertFalse(plan.wayland || plan.vulkanCompositor)
        prefs.edit().putString("dock-environment-$id","PLASMA").apply()
        val plasma=checkNotNull(dockOptions(guest,prefs,120))
        assertEquals(DesktopEnvironment.PLASMA,plasma.environment)
        assertTrue(plasma.gpu)
        assertFalse(plasma.wayland || plasma.vulkanCompositor)
        prefs.edit().putString("dock-environment-$id","XFCE").apply()
        assertNull(dockOptions(guest.copy(digest=images[1].sha),prefs,90))
        val custom=guest.copy(digest="imported")
        assertNull(dockOptions(custom,prefs,90))
        prefs.edit().putString("profile-$id","UBUNTU").apply()
        assertEquals(DesktopProfile.UBUNTU,dockOptions(custom,prefs,90)?.importProfile)
        assertNull(custom.desktopProfile(DesktopProfile.ALPINE))
        assertEquals(DesktopProfile.UBUNTU,guest.desktopProfile(DesktopProfile.ALPINE))
        assertEquals("profile=ubuntu\nenvironment=xfce\n",DesktopProfile.UBUNTU.scriptHeader(plan.environment))
        assertFalse(DesktopProfile.ALPINE.waylandAvailable(DesktopEnvironment.XFCE))
        assertEquals(listOf(DesktopEnvironment.LXQT), DesktopProfile.ALPINE.environments)
        prefs.edit().putString("dock-profile-$id","ALPINE").apply()
        assertNull(dockOptions(guest.copy(digest=images.first().sha),prefs,90))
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
