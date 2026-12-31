// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.provider.Settings as AndroidSettings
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
        inbox.arm(authOnly=true)
        inbox.offer(name,main)
        inbox.clear()
        inbox.arm(authOnly=true)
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

    @Test fun kvmFocusOnlyAppliesToAnOverlayAndCannotRequestRoot() {
        val dir=temp.newFolder()
        val name="luminux-kvm-show.request"
        File(dir,name).createNewFile()
        assertNull(CutefishInbox(dir,true,false).readMarker(name))
        val inbox=CutefishInbox(dir,true,true)
        val main=Handler(Looper.getMainLooper())
        inbox.arm()
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        inbox.arm(authOnly=true)
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertSame(CutefishRequest.ShowGuest,inbox.pending)
    }

    @Test fun kvmHelperAcceptsOnlyADisplayWithoutGpuOrHomeAccess() {
        val libs=File("/data/app/libs")
        val root=File("/data/user/0/app.luminux.android/no_backup/systems/linux-123/rootfs")
        val runtime=GuestRuntime(libs,temp.root)
        val id=java.util.UUID.randomUUID()
        assertEquals(listOf("su","-c","exec '/data/app/libs/libluminux-chroot.so' kvm '$root' $id"),
            runtime.chroot(root,"kvm",id))
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm") }
        assertThrows(IllegalArgumentException::class.java) { runtime.chroot(root,"kvm",id,RenderNode.FIRST) }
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

    @Test fun t3PairingLinksArePrivateAndRestrictedToOneLocalOrigin() {
        val base="http://127.0.0.1:3773"
        val url="$base/pair#token=8a_B-5~.a40"
        val local=checkNotNull(CutefishRequest.T3.parse(url))
        assertEquals(url,local.url)
        assertFalse(local.toString().contains("8a_B-5"))
        assertTrue(local.allows("$base/"))
        assertTrue(local.allows("$base/static/client.js"))
        for(other in listOf("http://example.org","https://127.0.0.1:3773","file:///tmp",
            "$base@evil.example","$base.as.example","http://localhost:3773","http://127.0.0.1:37730")) {
            assertFalse(local.allows("$other/"))
        }
        for(bad in listOf(url.replace("3773","1023"),url.replace("3773","65536"),
            url.replace("3773","03773"),url.replace("127.0.0.1","localhost"),
            url.replace("127.0.0.1","127.0.0.1@host"),url.replace("#","?"),
            url+"\n",url+"&arg=1",url+"/another",url+"a".repeat(1024),"$base/pair#token=short"))
            assertNull(CutefishRequest.T3.parse(bad))
        for(port in listOf(1024,65535)) assertNotNull(CutefishRequest.T3.parse(url.replace("3773","$port")))
        assertNull(CutefishRequest.parse("luminux-t3.request",true))
    }

    @Test fun fixedSettingsActionsWithFallbacksOnly() {
        val targets=mapOf(
            "wifi" to AndroidSettings.Panel.ACTION_WIFI,
            "bluetooth" to AndroidSettings.ACTION_BLUETOOTH_SETTINGS,
            "network" to AndroidSettings.Panel.ACTION_INTERNET_CONNECTIVITY,
            "vpn" to AndroidSettings.ACTION_VPN_SETTINGS,
            "hotspot" to AndroidSettings.ACTION_WIRELESS_SETTINGS,
            "privacy" to AndroidSettings.ACTION_PRIVACY_SETTINGS,
            "sound" to AndroidSettings.Panel.ACTION_VOLUME,
            "display" to AndroidSettings.ACTION_DISPLAY_SETTINGS,
            "device" to AndroidSettings.ACTION_DEVICE_INFO_SETTINGS,
            "power" to AndroidSettings.ACTION_BATTERY_SAVER_SETTINGS,
            "security" to AndroidSettings.ACTION_SECURITY_SETTINGS,
            "clock" to AndroidSettings.ACTION_DATE_SETTINGS,
            "keyboard" to AndroidSettings.ACTION_HARD_KEYBOARD_SETTINGS,
            "ime" to AndroidSettings.ACTION_INPUT_METHOD_SETTINGS,
            "pointer" to AndroidSettings.ACTION_SETTINGS
        )
        assertEquals(CutefishRequest.Panel.entries.map { it.token }.toSet(),targets.keys)
        for((key,action) in targets) {
            val request=CutefishRequest.parse("luminux-$key.request",false) as CutefishRequest.Panel
            assertEquals(action,request.actions().first())
            assertEquals(AndroidSettings.ACTION_SETTINGS,request.actions().last())
        }
        for(word in listOf("intent","admin","location","network/","Wifi","wifi.request.","bluetooth-extra"))
            assertNull(CutefishRequest.parse("luminux-$word.request",true))
    }

    @Test fun browserRequestOnlyLaunchesTheBrowserWithNoGuestData() {
        val dir=temp.newFolder()
        val inbox=CutefishInbox(dir,false)
        val name="luminux-browser.request"
        val file=File(dir,name)
        for(bad in listOf("luminux-Browser.request","luminux-browser-other.request","$name.extra","../$name"))
            assertNull(CutefishRequest.parse(bad,true))
        file.writeText("do not send")
        assertNull(inbox.readMarker(name))
        assertTrue(file.delete())
        Files.createSymbolicLink(file.toPath(),temp.newFile().toPath())
        assertNull(inbox.readMarker(name))
        assertTrue(file.delete())
        assertTrue(file.createNewFile())
        assertSame(CutefishRequest.Browser.DEFAULT,inbox.readMarker(name))
        val intent=CutefishRequest.Browser.DEFAULT.intents { throw AssertionError("No package lookup") }.single()
        val selector=checkNotNull(intent.selector)
        assertEquals(setOf(Intent.CATEGORY_LAUNCHER),intent.categories)
        assertEquals(setOf(Intent.CATEGORY_APP_BROWSER),selector.categories)
        for(part in listOf(intent,selector)) {
            assertEquals(Intent.ACTION_MAIN,part.action)
            assertNull(part.data)
            assertNull(part.extras)
            assertNull(part.clipData)
            assertNull(part.component)
            assertNull(part.getPackage())
        }
    }

    @Test fun braveIsAFixedOptionalTargetWithTheDefaultBrowserAsFallback() {
        val dir=temp.newFolder()
        val inbox=CutefishInbox(dir,false)
        val name="luminux-brave.request"
        for(bad in listOf("luminux-Brave.request","luminux-brave-beta.request","$name.extra","../$name"))
            assertNull(CutefishRequest.parse(bad,true))
        val file=File(dir,name)
        file.writeText("https://example.org")
        assertNull(inbox.readMarker(name))
        file.writeText("")
        val brave=CutefishRequest.Browser.BRAVE
        assertSame(brave,inbox.readMarker(name))
        val packages=mutableListOf<String>()
        val intents=brave.intents { pkg ->
            packages.add(pkg)
            Intent(Intent.ACTION_VIEW).setClassName(pkg,"BraveActivity").putExtra("unsafe","data")
        }
        assertEquals(listOf("com.brave.browser"),packages)
        assertEquals(2,intents.size)
        val first=intents.first()
        assertEquals("com.brave.browser",first.component?.packageName)
        assertEquals(Intent.ACTION_MAIN,first.action)
        assertEquals(setOf(Intent.CATEGORY_LAUNCHER),first.categories)
        assertNull(first.extras)
        assertNull(first.data)
        assertNull(first.clipData)
        val fallback=brave.intents { null }.single()
        assertEquals(setOf(Intent.CATEGORY_APP_BROWSER),fallback.selector?.categories)
        assertTrue(intents.last().filterEquals(fallback))
        assertTrue(brave.intents { Intent().setClassName("other.app","Main") }.single().filterEquals(fallback))
        assertTrue(brave.intents { throw SecurityException() }.single().filterEquals(fallback))
    }

    @Test fun aiShortcutsRequestOnlyTheFixedPublicLandingPages() {
        val targets=mapOf(
            "chatgpt" to "https://chatgpt.com/",
            "claude-desktop" to "https://claude.ai/",
            "antigravity" to "https://antigravity.google.com/",
            "freebuff-desktop" to "https://freebuff.com/app",
            "deepseek" to "https://chat.deepseek.com/",
            "gemini" to "https://gemini.google.com/app",
            "grok" to "https://grok.com/",
            "perplexity" to "https://www.perplexity.ai/"
        )
        assertEquals(targets,CutefishRequest.Chat.entries.associate { it.token to it.url })
        assertEquals("Freebuff Desktop",CutefishRequest.Chat.FREEBUFF.label)
        val dir=temp.newFolder()
        for((token,url) in targets) {
            val name="luminux-ai-$token.request"
            assertTrue(File(dir,name).createNewFile())
            for(catalog in listOf(false,true)) {
                val request=CutefishInbox(dir,catalog).readMarker(name) as CutefishRequest.Chat
                assertEquals(token,request.token)
                val intent=request.intent()
                assertEquals(Intent.ACTION_VIEW,intent.action)
                assertEquals(setOf(Intent.CATEGORY_BROWSABLE),intent.categories)
                assertEquals(url,intent.dataString)
                assertNull(intent.extras)
                assertNull(intent.selector)
                assertNull(intent.clipData)
                assertNull(intent.component)
                assertNull(intent.getPackage())
                assertEquals(0,intent.flags)
            }
        }
    }

    @Test fun signInIsExplicitAndT3AcceptsNoUnrelatedDesktopRequests() {
        val request=checkNotNull(BrowserAuth.parse("https://auth.openai.com/codex/device"))
        val browser=android.content.ComponentName("org.example.browser","org.example.browser.Browse")
        val probe=AndroidBrowser.probe()
        assertEquals("https://browser.invalid/",probe.dataString)
        for(link in listOf(request,CutefishRequest.Chat.CHATGPT)) {
            val intent=AndroidBrowser.intent(link,browser)
            assertEquals(browser,intent.component)
            assertEquals(Intent.ACTION_VIEW,intent.action)
            assertEquals(if(link===request) request.url else CutefishRequest.Chat.CHATGPT.url,intent.dataString)
            assertNull(intent.extras)
            assertNull(intent.clipData)
            assertNull(intent.selector)
        }
        val dir=temp.newFolder()
        val inbox=CutefishInbox(dir,true)
        val blocked="luminux-control-wifi-off.request"
        assertTrue(File(dir,blocked).createNewFile())
        val main=Handler(Looper.getMainLooper())
        assertFalse(inbox.fromWorkspace(request))
        inbox.arm(authOnly=true)
        inbox.offer(blocked,main)
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        assertTrue(inbox.fromWorkspace(request))
        assertFalse(inbox.fromWorkspace(request))
        assertSame(request,inbox.pending)
        inbox.clear()
        inbox.arm()
        assertFalse(inbox.fromWorkspace(request))
        val name="luminux-auth.request"
        assertNull(CutefishRequest.parse(name,true))
        Files.createSymbolicLink(File(dir,name).toPath(),temp.newFile().toPath())
        assertNull(inbox.readMarker(name))
    }

    @Test fun aiShortcutsRejectGuestAddressesAndStaleRequests() {
        val dir=temp.newFolder()
        val inbox=CutefishInbox(dir,true)
        val name="luminux-ai-chatgpt.request"
        for(bad in listOf("../$name","$name.extra","$name\n","luminux-ai-ChatGPT.request",
            "luminux-ai-claude.request","luminux-ai-chatgpt?prompt=42.request",
            "luminux-ai-freebuff.request","luminux-ai-freebuff-desktop?url=https://example.org.request",
            "luminux-ai-chatgpt.evil.example.request","luminux-ai-https://chatgpt.com/.request"))
            assertNull(CutefishRequest.parse(bad,true))
        val freebuff=File(dir,"luminux-ai-freebuff-desktop.request")
        freebuff.writeText("https://freebuff.com/app?prompt=42")
        assertNull(inbox.readMarker(freebuff.name))
        val file=File(dir,name)
        file.writeText("https://chatgpt.com/?prompt=42")
        assertNull(inbox.readMarker(name))
        assertTrue(file.delete())
        Files.createSymbolicLink(file.toPath(),temp.newFile().toPath())
        assertNull(inbox.readMarker(name))
        assertTrue(file.delete())
        assertTrue(file.createNewFile())
        val main=Handler(Looper.getMainLooper())
        inbox.arm()
        inbox.offer(name,main)
        inbox.clear()
        inbox.arm()
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertSame(CutefishRequest.Chat.CHATGPT,inbox.pending)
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
        val wifi="luminux-wifi.request"
        assertTrue(File(dir,wifi).createNewFile())
        val main=Handler(Looper.getMainLooper())
        inbox.offer(name,main)
        inbox.arm()
        shadowOf(main.looper).idle()
        assertNull(inbox.pending)
        inbox.offer(name,main)
        inbox.clear()
        inbox.arm()
        inbox.offer(wifi,main)
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertEquals(CutefishRequest.Panel.WIFI,inbox.pending)
        inbox.clear()
        inbox.arm()
        inbox.offer(name,main)
        shadowOf(main.looper).idle()
        assertEquals(CutefishRequest.Install("kate"),inbox.pending)
    }
}
