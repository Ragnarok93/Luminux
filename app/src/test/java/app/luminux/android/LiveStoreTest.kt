// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.os.Looper
import java.io.File
import java.nio.file.Files
import java.nio.file.attribute.PosixFilePermissions
import java.time.Duration
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import app.luminux.android.CutefishRequest.Maintenance

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
@LooperMode(LooperMode.Mode.PAUSED)
class LiveStoreTest {
    @get:Rule val temp=TemporaryFolder()
    private val main get()=shadowOf(Looper.getMainLooper())
    private fun await(condition:()->Boolean) {
        repeat(500) {
            main.idle()
            if(condition()) return
            Thread.sleep(10)
        }
        fail("Store did not reach the expected state")
    }
    private fun finish(store:LiveStore) {
        val done=CoroutineScope(Dispatchers.Main.immediate).launch { store.finish() }
        await { done.isCompleted }
    }

    @Test fun commandBoundaryIsSeparateFromPreferencesAndSettings() {
        for(action in Maintenance.entries) {
            val file="luminux-store-${action.operation}.request"
            assertEquals(action,CutefishRequest.parse(file,true))
            assertNull(CutefishRequest.parse(file,false))
            assertNull(CutefishRequest.parse("../$file",true))
            assertNull(CutefishRequest.parse("$file.extra",true))
        }
        for(bad in listOf("auto-on","auto-off","update --force","install-","install-a*","install-nano:amd64","install-vim-","check;id"))
            assertFalse(validStoreOperation(bad))
        for(op in listOf("update","check","install-vim","install-libc++1")) assertTrue(validStoreOperation(op))
        val output=mutableListOf<String>()
        readStoreProgress(("secret\n"+ "A".repeat(65536)+"LUMINUX_STORE_INSTALL\n"+
            "LUMINUX_STORE_REFRESH\nLUMINUX_STORE_UPGRADE\nLUMINUX_STORE_WINDOWS\nLUMINUX_STORE_INDEX\n").byteInputStream(),output::add)
        assertEquals(listOf("refresh","upgrade","windows","index"),output)
        val dir=temp.newFolder()
        val target=temp.newFile().apply { writeText("safe") }
        val path=File(dir,"luminux-store.status")
        Files.createSymbolicLink(path.toPath(),target.toPath())
        publishStoreStatus(dir,"2 update index off\n")
        assertEquals("safe",target.readText())
        assertEquals("2 update index off\n",path.readText())
        assertFalse(Files.isSymbolicLink(path.toPath()))
    }

    @Test fun localPackageMovesOnlyThePrivateRegularCopyIntoItsOwnWorker() {
        val digest="cd".repeat(32)
        val op="install-debfile-$digest"
        val session=temp.newFolder()
        val stage=temp.newFolder()
        val copy=File(session,"luminux-deb-$digest.deb")
        val target=File(stage,"luminux-local.deb")
        val original=temp.newFile().apply { writeText("private") }
        assertFalse(claimLocalDeb(session,stage,op))
        Files.createSymbolicLink(copy.toPath(),original.toPath())
        assertFalse(claimLocalDeb(session,stage,op))
        assertTrue(copy.delete())
        assertTrue(copy.mkdir())
        val keep=File(copy,"keep").apply { writeText("not a package") }
        assertFalse(claimLocalDeb(session,stage,op))
        assertEquals("not a package",keep.readText())
        assertTrue(keep.delete() && copy.delete())
        copy.writeText("")
        Files.setPosixFilePermissions(copy.toPath(),PosixFilePermissions.fromString("rw-------"))
        assertFalse(claimLocalDeb(session,stage,op))
        java.io.RandomAccessFile(copy,"rw").use { it.setLength(2L*1024*1024*1024+1) }
        assertFalse(claimLocalDeb(session,stage,op))
        copy.writeText("package")
        Files.setPosixFilePermissions(copy.toPath(),PosixFilePermissions.fromString("rw-r--r--"))
        assertFalse(claimLocalDeb(session,stage,op))
        Files.setPosixFilePermissions(copy.toPath(),PosixFilePermissions.fromString("rw-------"))
        assertFalse(claimLocalDeb(session,stage,op.dropLast(1)))
        assertFalse(claimLocalDeb(temp.newFolder(),stage,op))
        assertFalse(target.exists())
        Files.createSymbolicLink(target.toPath(),original.toPath())
        assertFalse(claimLocalDeb(session,stage,op))
        assertEquals("private",original.readText())
        assertTrue(target.delete())
        val before=Files.getAttribute(copy.toPath(),"unix:ino")
        assertTrue(claimLocalDeb(session,stage,op))
        assertFalse(copy.exists())
        assertEquals(before,Files.getAttribute(target.toPath(),"unix:ino"))
        assertEquals("package",target.readText())
        assertFalse(claimLocalDeb(session,stage,op))
    }

    @Test fun localDebUsesOnlyConfirmedPRootAndReportsTheVerificationStage() {
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val action=CutefishRequest.Install("debfile-"+"a".repeat(64))
        val op=action.operation
        val status=File(dir,"luminux-store.status")
        val release=CountDownLatch(1)
        val jobs=mutableListOf<String>()
        val store=LiveStore(RuntimeEnvironment.getApplication(),item,dir,nativeDesktop=true,
            executeNative={ _,_ -> fail("must never invoke chroot"); 125 }) { job,_ ->
            jobs.add(job)
            release.await(10,TimeUnit.SECONDS)
            108
        }
        assertFalse(store.supportsNative(op))
        store.submit(action)
        assertFalse(store.busy)
        store.prompt(op)
        store.submit(action,true)
        assertFalse(store.busy)
        store.submit(action)
        try { await { status.isFile && status.readText().endsWith(" $op verify off\n") } }
        finally { release.countDown() }
        finish(store)
        assertEquals(listOf(op),jobs)
        assertTrue(status.readText().endsWith(" $op deb-blocked off\n"))
        assertEquals("deb-invalid",storeResult(op,"verify",107))
        assertEquals("offline",storeResult(op,"refresh",101))
        assertEquals("space",storeResult(op,"verify",102))
        for(code in listOf(107,108)) assertEquals("failed",storeResult("install-vim","install",code))
    }

    @Test fun artcraftAcceptsOnlyBoundedPercentagesAndReportsVerificationFailures() {
        val op="install-artcraft-photocraft"
        val output=mutableListOf<String>()
        val markers=listOf("0","7","88","100","101","-1","7 /private/path","09","")
        readStoreProgress(markers.joinToString("") { "LUMINUX_STORE_ARTCRAFT_$it\n" }.byteInputStream(),output::add)
        assertEquals(listOf("artcraft-0","artcraft-7","artcraft-88","artcraft-100"),output)
        assertEquals("artcraft-invalid",storeResult(op,"install",106))
        assertEquals("failed",storeResult("install-vim","install",106))
        assertEquals("offline",storeResult(op,"artcraft-7",101))
        assertEquals("space",storeResult(op,"refresh",102))
    }

    @Test fun braveReportsOnlyKnownStagesAndKeepsExistingExitReasons() {
        val op="install-brave-browser"
        val stages=listOf("repo","download","package","install","verify")
        // Split a valid marker across the 8192-byte read boundary.
        val input="x".repeat(8190)+"\n"+stages.joinToString("") { "LUMINUX_STORE_BRAVE_${it.uppercase()}\n" }+
            "LUMINUX_STORE_BRAVE_UNKNOWN\nLUMINUX_STORE_BRAVE_REPO https://private\n"
        val output=mutableListOf<String>()
        readStoreProgress(input.byteInputStream(),output::add)
        assertEquals(stages.map { "brave-$it" },output)
        for(stage in output) {
            assertEquals("$stage-failed",storeResult(op,stage,100))
            assertEquals("$stage-failed",storeResult(op,stage,101))
            assertEquals("space",storeResult(op,stage,102))
            assertEquals("busy",storeResult(op,stage,103))
            assertEquals("done",storeResult(op,stage,0))
        }
        assertEquals("brave-start-failed",storeResult(op,"start",-1))
        assertEquals("brave-refresh-failed",storeResult(op,"refresh",101))
        assertEquals("brave-index-failed",storeResult(op,"index",1))
        assertEquals("brave-start-failed",storeResult(op,"/private/path",100))
        assertEquals("offline",storeResult("install-kate","refresh",101))
        assertEquals("failed",storeResult("update","brave-install",100))
    }

    @Test fun braveFailureKeepsTheLastStageWithoutExposingTheProcessLog() {
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val action=CutefishRequest.Install("brave-browser")
        val store=LiveStore(RuntimeEnvironment.getApplication(),item,dir) { op,emit ->
            assertEquals(action.operation,op)
            readStoreProgress(("LUMINUX_STORE_REFRESH\nLUMINUX_STORE_BRAVE_REPO\n"+
                "LUMINUX_STORE_BRAVE_DOWNLOAD\nerror in /private/path\n").byteInputStream(),emit)
            101
        }
        store.prompt(action.operation)
        store.submit(action)
        finish(store)
        val status=File(dir,"luminux-store.status").readText()
        assertTrue(status.endsWith(" install-brave-browser brave-download-failed off\n"))
        assertFalse(status.contains("/private"))
        assertFalse(store.busy)
    }

    @Test fun approvedJobSurvivesClosingAndConcurrentRequestsCannotStartAnother() {
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val entered=CountDownLatch(1)
        val release=CountDownLatch(1)
        val jobs=mutableListOf<String>()
        val store=LiveStore(RuntimeEnvironment.getApplication(),item,dir) { op,emit ->
            jobs.add(op)
            emit("install")
            entered.countDown()
            release.await(10,TimeUnit.SECONDS)
            101
        }
        val action=CutefishRequest.Install("kate")
        store.start { true }
        store.submit(action)
        assertFalse(store.busy)
        store.prompt(action.operation)
        store.cancelPrompt(action.operation)
        store.submit(action)
        assertFalse(store.busy)
        store.prompt(action.operation)
        store.submit(action)
        assertTrue(entered.await(5,TimeUnit.SECONDS))
        store.submit(Maintenance.CHECK)
        assertTrue(store.busy)
        store.stopScheduling()
        release.countDown()
        finish(store)
        assertEquals(listOf("install-kate"),jobs)
        assertTrue(File(dir,"luminux-store.status").readText().endsWith(" install-kate offline off\n"))
        assertFalse(store.busy)
    }

    @Test fun onlyConfirmedNativeCatalogRequestsUseTheNativeWorker() {
        val app=RuntimeEnvironment.getApplication()
        for(native in listOf(false,true)) {
            val dir=temp.newFolder()
            val item=Installed(dir,"Debian",Mode.CHROOT,0,cutefishBase.sha)
            val jobs=mutableListOf<String>()
            val store=LiveStore(app,item,dir,nativeDesktop=native,
                executeNative={ op,_ -> jobs.add("native-$op"); 125 }) { op,_ -> jobs.add(op); 0 }
            store.submit(Maintenance.CHECK,true)
            assertFalse(store.busy)
            store.prompt("check")
            store.submit(Maintenance.CHECK,true)
            if(native) await { !store.busy }
            else store.cancelPrompt("check")
            store.prompt("update")
            store.submit(Maintenance.UPDATE,true)
            assertFalse(store.busy)
            store.submit(Maintenance.UPDATE)
            finish(store)
            assertEquals(if(native) listOf("native-check","update") else listOf("update"),jobs)
        }
    }

    @Test fun windowsLaunchSummaryUsesKnownTokensWithoutPrivateNames() {
        assertEquals("Windows · x64 via FEX · Wine started · Zink over Xclipse Vulkan requested",
            windowsSummary("running xclipse x64\n"))
        assertTrue(windowsSummary("closed software x86\n")!!.contains("x86 via FEX"))
        assertTrue(windowsSummary("launching adreno arm64")!!.contains("ARM64"))
        assertEquals("Windows · MSI installer · Wine started",windowsSummary("running none msi"))
        assertEquals("Windows · Wine tools · Closed",windowsSummary("closed none tools"))
        assertNull(windowsSummary("closed software /home/user/private.exe"))
        assertNull(windowsSummary("running none x64\nsecret"))
        assertNull(windowsSummary("running none"))
        assertNull(reefSummary("running software"))
        val action=CutefishRequest.Install("hangover-wine")
        assertTrue(validStoreOperation(action.operation))
        assertEquals(action,CutefishRequest.parse("luminux-install-hangover-wine.request",true))
        assertNull(CutefishRequest.parse("luminux-install-hangover-wine.request",false))
    }

    @Test fun darlingOnlyStartsAfterAnExplicitConfirmationAndNeverViaApt() {
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.PROOT,0,cutefishBase.sha)
        val calls=mutableListOf<String>()
        val store=LiveStore(RuntimeEnvironment.getApplication(),item,dir) { op,_ -> calls.add(op); 105 }
        assertFalse(validStoreOperation("darling"))
        store.submit(Maintenance.DARLING)
        assertFalse(store.busy)
        store.prompt("darling")
        store.submit(Maintenance.DARLING)
        await { !store.busy }
        finish(store)
        assertEquals(listOf("darling"),calls)
        assertTrue(File(dir,"luminux-store.status").readText().endsWith(" darling expired off\n"))
    }

    @Test fun darlingReportsUseFixedMessagesWithoutApplicationNamesOrGraphicsClaims() {
        assertEquals("Darling · Launch requested",reefSummary("darling-launching none\n"))
        assertEquals("Darling · Closed",reefSummary("darling-closed none"))
        assertEquals("Darling · Launch failed",reefSummary("darling-failed none"))
        assertNull(reefSummary("darling-launching xclipse"))
        assertNull(reefSummary("darling-failed none\n/home/private.app"))
        assertNull(windowsSummary("darling-closed none arm64"))
    }

    @Test fun reefHasItsOwnScheduleAndNeverOptsInOtherPackages() {
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val marker=File(dir,"rootfs/var/lib/luminux-reef/managed")
        marker.parentFile!!.mkdirs()
        marker.writeText("")
        var now=marker.lastModified()+86_400_000
        val calls=mutableListOf<String>()
        val app=RuntimeEnvironment.getApplication()
        fun open()=LiveStore(app,item,dir,{now}) { op,_ ->
            calls.add(op)
            0
        }.also {
            it.start { true }
            main.idleFor(Duration.ofSeconds(16))
        }
        val first=open()
        await { !first.busy && calls.isNotEmpty() }
        finish(first)
        finish(open())
        assertEquals(listOf("reef-update"),calls)
        app.getSharedPreferences("cutefish-updates",0).edit()
            .putBoolean("reef-enabled-${dir.name}",false).apply()
        now+=86_400_000
        val later=open()
        later.prompt("auto-on")
        later.submit(Maintenance.ENABLE)
        finish(later)
        assertEquals(listOf("reef-update","debian-update"),calls)
        assertTrue(reefSummary("launching xclipse\n")!!.contains("Vulkan requested"))
        assertTrue(reefSummary("imported none\n")!!.contains("Choose Open"))
        assertTrue(reefSummary("import-failed none")!!.contains("Import failed"))
        assertTrue(reefSummary("existing none")!!.contains("Existing app kept"))
        assertTrue(reefSummary("framework none")!!.contains("macOS framework"))
        assertNull(reefSummary("framework software"))
        assertNull(windowsSummary("framework none none"))
        assertNull(reefSummary("imported software"))
        assertNull(windowsSummary("imported none arm64"))
        assertNull(reefSummary("launching /home/path"))
        assertNull(reefSummary("closed software\nsensitive"))
    }

    @Test fun dailyUpdatesCombineOnlyEnabledManagedTargets() {
        val app=RuntimeEnvironment.getApplication()
        val prefs=app.getSharedPreferences("cutefish-updates",0)
        val cases=listOf("debian-update","reef-update","debian-reef-update","windows-update",
            "debian-windows-update","runtimes-update","update")
        for((index,expected) in cases.withIndex()) {
            val dir=temp.newFolder()
            val item=Installed(dir,"Debian",Mode.PROOT,0,cutefishBase.sha)
            val bits=index+1
            val now=System.currentTimeMillis()+90_000_000L
            val jobs=mutableListOf<String>()
            for(runtime in ManagedRuntime.entries) {
                val marker=File(dir,"rootfs/var/lib/luminux-${runtime.token}/managed")
                marker.parentFile!!.mkdirs()
                marker.writeText("")
            }
            prefs.edit().putBoolean(dir.name,bits and 1!=0)
                .putBoolean("reef-enabled-${dir.name}",bits and 2!=0)
                .putBoolean("windows-enabled-${dir.name}",bits and 4!=0).apply()
            val store=LiveStore(app,item,dir,{now}) { op,_ -> jobs.add(op); 0 }
            store.start { true }
            main.idleFor(Duration.ofSeconds(16))
            await { jobs.isNotEmpty() && !store.busy }
            finish(store)
            assertEquals(listOf(expected),jobs)
            assertEquals(bits and 1!=0,prefs.contains("last-${dir.name}"))
            assertEquals(bits and 2!=0,prefs.contains("reef-last-${dir.name}"))
            assertEquals(bits and 4!=0,prefs.contains("windows-last-${dir.name}"))
            if(expected!="update") assertNull(CutefishRequest.parse("luminux-store-$expected.request",true))
        }
    }

    @Test fun windowsIsManagedByDefaultAndManualUpdateAllStillWorksWhenDisabled() {
        val app=RuntimeEnvironment.getApplication()
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val marker=File(dir,"rootfs/var/lib/luminux-windows/managed")
        marker.parentFile!!.mkdirs()
        marker.writeText("")
        val jobs=mutableListOf<String>()
        val now=marker.lastModified()+86_400_000L
        val store=LiveStore(app,item,dir,{now}) { op,_ -> jobs.add(op); 0 }
        store.start { true }
        main.idleFor(Duration.ofSeconds(16))
        await { jobs.isNotEmpty() && !store.busy }
        assertEquals(listOf("windows-update"),jobs)
        app.getSharedPreferences("cutefish-updates",0).edit()
            .putBoolean("windows-enabled-${dir.name}",false).apply()
        store.prompt("update")
        store.submit(Maintenance.UPDATE)
        finish(store)
        assertEquals(listOf("windows-update","update"),jobs)
    }

    @Test fun autoUpdatesAreOptInAndRememberTheLastRunAcrossRestarts() {
        val dir=temp.newFolder()
        val item=Installed(dir,"Debian",Mode.PROOT,0,cutefishBase.sha)
        var now=100000000L
        val calls=mutableListOf<String>()
        fun open(target:Installed=item)=LiveStore(RuntimeEnvironment.getApplication(),target,dir,{now}) { op,_ ->
            calls.add(op)
            0
        }.also {
            it.start { true }
            main.idleFor(Duration.ofSeconds(16))
        }
        val first=open()
        assertFalse(first.busy)
        first.prompt("auto-on")
        first.submit(Maintenance.ENABLE)
        finish(first)
        assertEquals(listOf("debian-update"),calls)
        finish(open())
        now+=86400000L
        finish(open(item.copy(folder=temp.newFolder())))
        assertEquals(1,calls.size)
        val next=open()
        await { calls.size==2 && !next.busy }
        assertEquals(2,calls.size)
        next.prompt("auto-off")
        next.submit(Maintenance.DISABLE)
        finish(next)
        now+=86400000L
        finish(open())
        assertEquals(2,calls.size)
    }
}
