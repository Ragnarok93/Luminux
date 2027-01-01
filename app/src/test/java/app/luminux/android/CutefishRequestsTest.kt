// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.os.Handler
import android.os.Looper
import java.io.File
import java.nio.file.Files
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
@LooperMode(LooperMode.Mode.PAUSED)
class CutefishRequestsTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun kvmRequiresAChrootCatalogSessionAndFreshEmptyRequest() {
        val dir=temp.newFolder()
        val name="luminux-kvm.request"
        val marker=File(dir,name)
        marker.createNewFile()
        assertNull(CutefishInbox(dir,false,true).readMarker(name))
        assertNull(CutefishInbox(dir,true,false).readMarker(name))
        assertNull(CutefishRequest.parse("luminux-install-luminux-kvm.request",true,false))
        assertNull(CutefishRequest.parse("luminux-kvm-extra.request",true,true))
        for (suffix in listOf("system", "render")) {
            val full="luminux-kvm-$suffix.request"
            assertNull(CutefishRequest.parse(full,true,false))
            assertNull(CutefishRequest.parse(full,false,true))
            val request=CutefishRequest.parse(full,true,true) as CutefishRequest.Kvm
            assertTrue(request.system)
            assertEquals(suffix=="render",request.render)
        }
        val inbox=CutefishInbox(dir,true,true)
        val main=Handler(Looper.getMainLooper())
        inbox.arm()
        inbox.offer(name,main)
        inbox.clear()
        inbox.arm()
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertTrue(inbox.pending is CutefishRequest.Kvm)
        assertNotSame(inbox.pending,inbox.readMarker(name))
        marker.writeText("sudo")
        assertNull(inbox.readMarker(name))
        assertTrue(marker.delete())
        Files.createSymbolicLink(marker.toPath(),temp.newFile().toPath())
        assertNull(inbox.readMarker(name))
    }

    @Test fun obsoleteHostUiMarkersAreRejectedEvenInTrustedSessions() {
        val dir=temp.newFolder()
        val inbox=CutefishInbox(dir,true,true)
        val main=Handler(Looper.getMainLooper())
        inbox.arm()
        for(token in listOf("kvm-show","browser","brave","auth","t3","ai-chatgpt","ai-claude-desktop",
                "ai-gemini","wifi","bluetooth","vpn","lapdock","sound","device","network","power","security",
                "hotspot","privacy","clock","ime","keyboard","pointer","display","control-wifi-off",
                "control-wifi-networks","control-input-method","control-rotation-on","control-vpn-profiles")) {
            val name="luminux-$token.request"
            val marker=File(dir,name)
            marker.createNewFile()
            assertNull(inbox.readMarker(name))
            marker.writeText("http://127.0.0.1:3773/pair#token=sample-capability")
            assertNull(inbox.readMarker(name))
            inbox.offer(name,main)
        }
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        val kvm=File(dir,"luminux-kvm.request")
        kvm.createNewFile()
        inbox.offer(kvm.name,main)
        shadowOf(main.looper).idle()
        val request=inbox.pending as CutefishRequest.Kvm
        assertFalse(request.system)
        assertTrue(request.render)
    }

    @Test fun kvmHelperAcceptsOnlyApprovedRenderNodesAndNoHomePath() {
        val libs=File("/data/app/libs")
        val root=File("/data/user/0/app.luminux.android/no_backup/systems/linux-123/rootfs")
        val runtime=GuestRuntime(libs,temp.root)
        val id=java.util.UUID.randomUUID()
        assertEquals(listOf("su","-c","exec '/data/app/libs/libluminux-chroot.so' kvm '$root' $id"),
            runtime.chroot(root,"kvm",id))
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm") }
        assertTrue(runtime.chroot(root,"kvm",id,RenderNode.FIRST).last().endsWith("$id 128"))
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm",id,RenderNode.KGSL) }
        assertTrue(runtime.chroot(root,"kvm-system",id,RenderNode.SECOND).last().endsWith("$id 129"))
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm-system",id,RenderNode.KGSL) }
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm",id,home=id) }
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm -e",id) }
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(File(root,".."),"kvm",id) }
    }

    @Test fun kvmDrainWaitsForExitAndBoundsAnUnresponsiveWorker() = runBlocking {
        val dir=temp.newFolder()
        val marker=File(dir,"luminux-kvm.stop")
        val active=Job()
        val stopped=launch {
            withTimeout(5_000) { while(!marker.exists()) delay(5) }
            assertEquals(0L,marker.length())
            active.complete()
        }
        drainKvm(dir,active,5_000)
        assertTrue(active.isCompleted)
        stopped.join()
        assertTrue(marker.delete())
        val keep=temp.newFile().apply { writeText("keep") }
        Files.createSymbolicLink(marker.toPath(),keep.toPath())
        val stuck=Job()
        withTimeout(5_000) { drainKvm(dir,stuck,20) }
        assertTrue(stuck.isActive)
        stuck.cancel()
        assertEquals("keep",keep.readText())
    }

    @Test fun kvmStatusDoesNotWriteThroughAnUntrustedLink() {
        val dir=temp.newFolder()
        val path=File(dir,"luminux-kvm.status")
        val other=temp.newFile().apply { writeText("keep") }
        Files.createSymbolicLink(path.toPath(),other.toPath())
        publishKvmState(dir,"unavailable")
        assertEquals("keep",other.readText())
        assertEquals("unavailable",path.readText())
        assertFalse(Files.isSymbolicLink(path.toPath()))
    }

    @Test fun requireASingleConcreteDebianNameFromAKnownSystem() {
        fun parse(name:String,catalog:Boolean=true)=CutefishRequest.parse("luminux-install-$name.request",catalog)
        for(valid in listOf("libstdc++6","kate","qt6-base-dev","python3.13","7zip","fd","brave-browser")) {
            assertEquals(CutefishRequest.Install(valid),parse(valid))
            assertNull(parse(valid,false))
        }
        for(invalid in listOf("","z","Apt","--force-yes","pkg-","pkg+","../nano","nano git",
            "nano:amd64","kate=2","vim*","lib.*","git\n","pkg_1","nano;id","brave-browser --allow-unauthenticated","a".repeat(81)))
            assertNull(invalid,parse(invalid))
    }

    @Test fun localPackageMarkerRequiresAnExactDigestAndTrustedDesktop() {
        val digest="0123456789abcdef".repeat(4)
        val dir=temp.newFolder()
        val action=CutefishRequest.Install("debfile-$digest")
        val filename="luminux-install-debfile-$digest.request"
        val marker=File(dir,filename)
        assertTrue(marker.createNewFile())
        assertNull(CutefishInbox(dir,false).readMarker(filename))
        assertEquals(action,CutefishInbox(dir,true).readMarker(filename))
        assertTrue(validStoreOperation(action.operation))
        marker.writeText("/home/luminux/Downloads/file.deb")
        assertNull(CutefishInbox(dir,true).readMarker(filename))
        for(bad in listOf("",digest.drop(1),digest+"a",digest.uppercase(),"z".repeat(64),
            "$digest.deb","../$digest","file-name","$digest\n")) {
            assertNull(CutefishRequest.parse("luminux-install-debfile-$bad.request",true))
            assertFalse(validStoreOperation("install-debfile-$bad"))
        }
    }

    @Test fun acceptOnlyEmptyRegularSessionMarkersAndDiscardOldOrRepeatedEvents() {
        val dir=temp.newFolder()
        val inbox=CutefishInbox(dir,true)
        val name="luminux-install-kate.request"
        val marker=File(dir,name)
        assertNull(inbox.readMarker(name))
        marker.writeText("ignored")
        assertNull(inbox.readMarker(name))
        assertTrue(marker.delete())
        Files.createSymbolicLink(marker.toPath(),temp.newFile().toPath())
        assertNull(inbox.readMarker(name))
        assertTrue(marker.delete())
        assertTrue(marker.createNewFile())
        val check="luminux-store-check.request"
        assertTrue(File(dir,check).createNewFile())
        val main=Handler(Looper.getMainLooper())
        inbox.offer(name,main)
        inbox.arm()
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        inbox.offer(name,main)
        inbox.clear()
        inbox.arm()
        inbox.offer(check,main)
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertEquals(CutefishRequest.Maintenance.CHECK,inbox.pending)
        inbox.clear()
        inbox.arm()
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertEquals(CutefishRequest.Install("kate"),inbox.pending)
    }
}
