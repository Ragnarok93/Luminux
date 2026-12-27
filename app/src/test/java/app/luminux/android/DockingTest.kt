// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.*

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class DockingTest {
    @Test fun x11PartialUpdateCanRebuildTheWholePictureAfterHardwareFallback() {
        val size=Resolution.HD.standard
        val stream=ByteArrayOutputStream()
        DataOutputStream(stream).use { out ->
            fun pixel(x:Int,y:Int,color:Int) {
                out.writeShort(0);out.writeShort(1)
                out.writeShort(x);out.writeShort(y)
                out.writeShort(1);out.writeShort(1);out.writeInt(0)
                out.writeInt(Integer.reverseBytes(color))
            }
            pixel(0,0,0x112233)
            out.writeByte(2) // Bell, then a cursor-only update.
            out.writeShort(0);out.writeShort(1)
            out.writeLong(0);out.writeInt(-239)
            pixel(size.width-1,size.height-1,0x336699)
        }
        val reader=FrameReader(DataInputStream(stream.toByteArray().inputStream()),DataOutputStream(ByteArrayOutputStream()),size)
        val pixels=IntArray(size.width*size.height)
        val stage=X11Pixels(size)
        reader.request(false)
        assertTrue(reader.receive(pixels))
        stage.update(pixels,reader.left,reader.top,reader.right,reader.bottom)
        reader.request(true)
        assertFalse(reader.receive(pixels))
        assertTrue(reader.receive(pixels))
        assertFalse(reader.pixelUpdate)
        reader.request(true)
        assertTrue(reader.receive(pixels))
        assertTrue(reader.firstByteNs>=reader.requestNs)
        stage.update(pixels,reader.left,reader.top,reader.right,reader.bottom)
        assertEquals(32*16,stage.damage.area)
        val bitmap=updateBitmap(null,pixels,size,reader)
        assertEquals(0xff112233.toInt(),bitmap.getPixel(0,0))
        assertEquals(0xff336699.toInt(),bitmap.getPixel(size.width-1,size.height-1))
        val old=bitmap.copy(android.graphics.Bitmap.Config.ARGB_8888,false)
        val restored=updateBitmap(old,pixels,size,reader)
        assertNotSame(old,restored)
        assertEquals(0xff112233.toInt(),restored.getPixel(0,0))
        assertSame(restored,updateBitmap(restored,pixels,size,reader))
    }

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
        assertTrue(options.direct)
        prefs.edit().putBoolean("wayland-$id",false).apply()
        assertFalse(checkNotNull(dockOptions(guest,prefs,120)).direct)
        prefs.edit().putBoolean("x11HardwareFrames-$id",true).putBoolean("hardwareFrames-$id",false).apply()
        assertTrue(checkNotNull(dockOptions(guest,prefs,120)).direct)
        prefs.edit().putBoolean("wayland-$id",true).apply()
        assertFalse(checkNotNull(dockOptions(guest,prefs,120)).direct)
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
        assertFalse(plan.wayland || plan.vulkanCompositor || plan.direct)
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
