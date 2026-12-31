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
            pixel(10,12,0xabcdef)
        }
        val reader=FrameReader(DataInputStream(stream.toByteArray().inputStream()),DataOutputStream(ByteArrayOutputStream()),size)
        val pixels=IntArray(size.width*size.height)
        val stage=X11Pixels(size)
        reader.request(false)
        assertTrue(reader.receive(stage))
        reader.request(true)
        assertFalse(reader.receive(stage))
        assertTrue(reader.receive(stage))
        assertFalse(reader.pixelUpdate)
        assertEquals(0,reader.payloadBytes)
        assertEquals(0,reader.rectangles)
        assertEquals(size.width*size.height,stage.damage.area)
        reader.request(true)
        assertTrue(reader.receive(stage))
        assertTrue(reader.firstByteNs>=reader.requestNs)
        assertEquals(32*16,stage.damage.area)
        stage.decode(pixels)
        val bitmap=updateBitmap(null,pixels,size,reader)
        assertEquals(0xff112233.toInt(),bitmap.getPixel(0,0))
        assertEquals(0xff336699.toInt(),bitmap.getPixel(size.width-1,size.height-1))
        val old=bitmap.copy(android.graphics.Bitmap.Config.ARGB_8888,false)
        val restored=updateBitmap(old,pixels,size,reader)
        assertNotSame(old,restored)
        assertEquals(0xff112233.toInt(),restored.getPixel(0,0))
        reader.request(true)
        assertTrue(reader.receive(pixels))
        assertSame(restored,updateBitmap(restored,pixels,size,reader))
        assertEquals(0xffabcdef.toInt(),restored.getPixel(10,12))
        assertEquals(0xff112233.toInt(),restored.getPixel(0,0))
        assertEquals(0xff336699.toInt(),restored.getPixel(size.width-1,size.height-1))
    }

    @Test fun x11VulkanSessionShowsTheSameModeInDetailsAndCopiedResults() {
        val file=File(RuntimeEnvironment.getApplication().filesDir,"screen")
        val size=Resolution.HD.standard
        for(direct in listOf(false,true)) {
            val link=DesktopLink(file,size,SYSTEM,direct=direct)
            assertTrue(link.rateSummary().contains("Waiting for frames"))
            link.frame=android.graphics.Bitmap.createBitmap(1,1,android.graphics.Bitmap.Config.ARGB_8888)
            val status="System Vulkan selected · "+if(direct) "Bitmap fallback" else "Bitmap · Direct presentation off"
            assertTrue(link.rateSummary().contains(status))
            assertTrue(link.rateSummary(includeSelection=true).contains(status))
            link.stop()
        }
    }

    @Test fun cutefishReportsTheActivePathAndResetsMeasurementsOnFallback() {
        val file=File(RuntimeEnvironment.getApplication().filesDir,"screen")
        val link=DesktopLink(file,Resolution.HD.standard,wayland=true,nativeCutefish=true)
        try {
            assertEquals("Waiting for frames",link.capturePath.cutefishSource())
            link.noteCapturePath(WaylandCapturePath.CUTEFISH_DIRECT)
            assertTrue("Wayland · Cutefish · Direct shared memory" in link.transport)
            assertFalse("labwc" in link.transport)
            link.rate.record(1)
            link.rate.record(8_333_334)
            link.transfer.record(1234567,1024)
            link.noteCapturePath(WaylandCapturePath.CUTEFISH_DIRECT)
            assertNotNull(link.rate.pacing())
            assertNotNull(link.transfer.summary())
            link.noteCapturePath(WaylandCapturePath.WLR_FALLBACK)
            assertTrue("Wayland · labwc · wlr screencopy" in link.transport)
            assertTrue("Cutefish fallback" in link.transport)
            assertFalse("after ext failure" in link.transport)
            assertEquals("Outer labwc session",link.capturePath.cutefishSource())
            assertNull(link.rate.pacing())
            assertNull(link.transfer.summary())
        } finally { link.stop() }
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

    @Test fun cutefishDockAlwaysUsesDebianWaylandWithoutChangingTheX11Preference() {
        val app=RuntimeEnvironment.getApplication()
        val prefs=app.getSharedPreferences("dock-cutefish",Context.MODE_PRIVATE)
        val id="linux-cutefish"
        val item=Installed(File(app.filesDir,id),"Debian",Mode.PROOT,0,cutefishBase.sha)
        prefs.edit().putString(DOCK_SYSTEM,id).putString(DOCK_MODE,Mode.PROOT.name)
            .putString("resolution-$id",Resolution.HD.name).putBoolean("wayland-$id",false)
            .putString("dock-environment-$id","CUTEFISH").putString("dock-profile-$id","DEBIAN").apply()
        val options=checkNotNull(dockOptions(item,prefs,120))
        assertEquals(DesktopEnvironment.CUTEFISH,options.environment)
        assertTrue(options.wayland)
        assertFalse(options.nativeCutefish)
        assertFalse(options.darlingProot)
        assertFalse(options.cutefishServices)
        assertFalse(prefs.getBoolean("wayland-$id",true))
        assertNull(dockOptions(item.copy(digest=images[2].sha),prefs,120))
        prefs.edit().putBoolean(nativeCutefishKey(id),true).putBoolean(darlingProotKey(id),true)
            .putBoolean(cutefishServicesKey(id,Mode.PROOT),true).apply()
        val nested=checkNotNull(dockOptions(item,prefs,120))
        assertTrue(nested.nativeCutefish && nested.wayland)
        assertTrue(nested.darlingProot)
        assertTrue(nested.cutefishServices)
        prefs.edit().putString(DOCK_MODE,Mode.CHROOT.name).apply()
        assertFalse(checkNotNull(dockOptions(item.copy(mode=Mode.CHROOT),prefs,120)).darlingProot)
        assertFalse(checkNotNull(dockOptions(item.copy(mode=Mode.CHROOT),prefs,120)).cutefishServices)
        prefs.edit().putString(DOCK_MODE,Mode.PROOT.name).putString("profile-$id","DEBIAN").apply()
        assertFalse(checkNotNull(dockOptions(item.copy(digest="imported"),prefs,120)).darlingProot)
        assertFalse(checkNotNull(dockOptions(item.copy(digest="imported"),prefs,120)).cutefishServices)
        assertTrue(nested.cutefishDirect)
        assertEquals(120,nested.refresh)
        prefs.edit().putBoolean(cutefishDirectKey(id),false).apply()
        val parent=checkNotNull(dockOptions(item,prefs,120))
        assertFalse(parent.cutefishDirect)
        assertTrue(parent.direct && parent.nativeCutefish)
        prefs.edit().putString("dock-environment-$id","LXQT").apply()
        assertFalse(checkNotNull(dockOptions(item,prefs,120)).nativeCutefish)
        assertFalse(checkNotNull(dockOptions(item,prefs,120)).darlingProot)
        assertTrue(prefs.getBoolean(nativeCutefishKey(id),false))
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
