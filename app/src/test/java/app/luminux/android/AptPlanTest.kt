package app.luminux.android

import android.content.ContextWrapper
import android.content.pm.ApplicationInfo
import java.io.File
import java.nio.file.Files
import java.nio.file.attribute.PosixFilePermission.OWNER_WRITE
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class AptPlanTest {
    private fun verifyProot(command:Command,darling:Boolean=false) {
        val binary=if(darling) "libproot-darwin" else "libproot"
        assertEquals(Mode.PROOT,command.mode)
        assertEquals("$binary.so",File(command.args.first()).name)
        val loader=command.env.single { it.startsWith("PROOT_LOADER=") }.substringAfter('=')
        assertEquals("$binary-loader.so",File(loader).name)
    }

    private fun packageContext():ContextWrapper {
        // Robolectric doesn't install the APK's native libraries. Planning
        // needs the directory name but never executes the ARM64 binaries.
        val app=RuntimeEnvironment.getApplication()
        return object:ContextWrapper(app) {
            private val info=ApplicationInfo(app.applicationInfo).apply {
                nativeLibraryDir=File(app.filesDir,"lib").absolutePath
            }
            override fun getApplicationInfo()=info
        }
    }

    @Test fun nativeCutefishRequiresMatchingProfileAndUpdatedShellResources() {
        val context=packageContext()
        for(mode in Mode.entries) {
            val folder=File(context.filesDir,"cutefish-$mode")
            val item=Installed(folder,"Debian",mode,0,cutefishBase.sha)
            val options=LaunchOptions(mode,environment=DesktopEnvironment.CUTEFISH,nativeCutefish=true)
            val failure=assertThrows(IllegalStateException::class.java) {
                plan(context,item,Task.DESKTOP,"",options)
            }
            assertTrue(failure.message.orEmpty().contains("Install Cutefish preview"))
            assertThrows(IllegalArgumentException::class.java) {
                plan(context,item.copy(digest=images[2].sha),Task.DESKTOP,"",options)
            }
            assertThrows(IllegalArgumentException::class.java) {
                plan(context,item,Task.DESKTOP,"",options.copy(environment=DesktopEnvironment.LXQT,wayland=true))
            }
        }
    }

    @Test fun cutefishStagesItsPrivateClientsOnlyForSetupInTheAptDirectory() {
        val context=packageContext()
        val scripts=listOf("cutefish-store.py","cutefish-chromium.py").associateWith { asset ->
            context.assets.open(asset).use { it.readBytes() }.also { assertTrue(it.isNotEmpty()) }
        }
        for(mode in Mode.entries) {
            val folder=File(context.filesDir,"store-$mode")
            check(File(folder,"rootfs/etc").mkdirs())
            val item=Installed(folder,"Debian",mode,0,cutefishBase.sha)
            val options=LaunchOptions(mode,environment=DesktopEnvironment.CUTEFISH)
            for((reef,windows) in listOf(false to true,true to false,false to false)) {
                val setup=plan(context,item,Task.SETUP,"",options.copy(includeReef=reef,includeWindows=windows))
                try {
                    val lines=setup.args.last().lines()
                    assertTrue("include_reef="+(if(reef) "on" else "off") in lines)
                    assertTrue("include_windows="+(if(windows) "on" else "off") in lines)
                    assertEquals(Mode.PROOT,setup.mode)
                } finally { removeTree(checkNotNull(setup.aptStage)) }
            }
            for(task in listOf(Task.SETUP,Task.REFRESH,Task.INSTALL)) {
                val command=plan(context,item,task,"nano",options.copy(darlingProot=true))
                val stage=checkNotNull(command.aptStage)
                try {
                    verifyProot(command)
                    assertTrue("-0" in command.args && "-i" !in command.args)
                    assertFalse("LUMINUX_DARLING_PROOT" in command.args.last())
                    assertTrue("${stage.path}:/tmp" in command.args)
                    val refresh="/opt/luminux-cutefish/current/usr/bin/luminux-store --refresh-index"
                    val script=command.args.last()
                    assertEquals(task==Task.REFRESH,script.contains(refresh))
                    if(task==Task.REFRESH) {
                        assertTrue("\nrefresh_apt\nif [ -x /opt/luminux-cutefish/current/usr/bin/luminux-store ]; then" in script)
                        assertTrue(script.indexOf(refresh)>script.indexOf("\nrefresh_apt\n"))
                    }
                    for((asset,packaged) in scripts) {
                        val file=File(stage,asset)
                        if(task==Task.SETUP) {
                            assertArrayEquals(packaged,file.readBytes())
                            assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(file.toPath()))
                        } else assertFalse(file.exists())
                        assertFalse(File(folder,"rootfs/tmp/$asset").exists())
                    }
                    if(task==Task.SETUP) {
                        assertTrue("include_reef=on" in script.lines())
                        assertTrue("include_windows=on" in script.lines())
                    }
                    for(name in listOf("cutefish-settings","cutefish-filemanager","cutefish-system-monitor")) {
                        val client=File(stage,name)
                        if(task==Task.SETUP) {
                            assertTrue(client.length()>0)
                            assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(client.toPath()))
                        } else assertFalse(client.exists())
                    }
                } finally { removeTree(stage) }
            }
        }
    }

    @Test fun nativeCutefishStagesThePackagedExecutableOnlyWhenSelected() {
        // Keep the same Unix socket path limit as on the phone.
        val short=Files.createTempDirectory("cf-").toFile()
        try {
            val context=object:ContextWrapper(packageContext()) {
                override fun getFilesDir()=short
            }
            val item=Installed(short,"Debian",Mode.PROOT,0,cutefishBase.sha)
            val root=File(short,"rootfs")
            val bundle=File(root,"opt/luminux-cutefish/current/usr")
            check(File(root,"etc").mkdirs())
            check(File(root,"usr/bin").mkdirs())
            check(File(bundle,"bin").mkdirs())
            for(tool in listOf("lxqt-panel","labwc","wlr-randr","pcmanfm-qt","qterminal")) File(root,"usr/bin/$tool").createNewFile()
            for(app in listOf("filemanager","terminal","calculator","text-editor"))
                File(bundle,"bin/cutefish-$app").createNewFile()
            val defaults=LaunchOptions(Mode.PROOT,environment=DesktopEnvironment.CUTEFISH,refresh=120,cutefishServices=true)
            val sessionDirs=mutableSetOf<File>()
            fun verifyDarwinTools(dir:File) {
                assertTrue(sessionDirs.add(dir))
                for(name in listOf("darwin_bundle.py","darwin_runtime.py","darwin_install.py","darwin_setup.py")) {
                    val file=File(dir,name)
                    assertArrayEquals(context.assets.open(name).use { it.readBytes() },file.readBytes())
                    assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(file.toPath()))
                    assertFalse(File(root,"tmp/$name").exists())
                }
                assertFalse(File(dir,".luminux-darwin").exists())
            }
            fun verify(options:LaunchOptions,flag:String,mapped:Boolean=false) {
                val command=plan(context,item,Task.DESKTOP,"",options)
                verifyProot(command,mapped)
                assertTrue(command.wayland)
                assertEquals(options.nativeCutefish,command.nativeCutefish)
                assertEquals(options.zink,command.zink)
                assertEquals(120,command.refresh)
                val dir=checkNotNull(command.screen)
                verifyDarwinTools(dir)
                for(name in listOf("luminux-menu-gtk3.so","luminux-menu-qt5.so","luminux-menu-qt6.so","luminux-audacity-ipc.so","reaper_luminux.so","libEGL_luminux.so.0","libgallium-luminux.so","luminux-client-vk","luminux-client-gl","menu_integration.py","electron_controls.py")) {
                    val staged=File(dir,name)
                    assertEquals(options.nativeCutefish,staged.isFile)
                    if(staged.isFile) {
                        val asset=if(!name.endsWith(".py")) "guest/glibc/$name" else name
                        assertArrayEquals(context.assets.open(asset).use { it.readBytes() },staged.readBytes())
                        assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(staged.toPath()))
                    }
                }
                assertEquals(item.hasCutefishStore(),File(dir,"ReefFixture.app/Contents/MacOS/ReefFixture").canExecute())
                val uid=android.os.Process.myUid()
                assertFalse("-0" in command.args)
                assertTrue("-i" in command.args)
                assertEquals(if(mapped) "$uid:$uid" else "1000:1000",command.args[command.args.indexOf("-i")+1])
                assertEquals(mapped,"${dir.path}/passwd:/etc/passwd" in command.args)
                if(mapped) {
                    assertTrue("luminux:x:$uid:$uid:" in File(dir,"passwd").readText())
                    assertTrue("luminux:x:1000:1000:" in File(root,"etc/passwd").readText())
                }
                for(client in listOf("cutefish-filemanager","cutefish-settings","cutefish-system-monitor")) {
                    val staged=File(dir,client)
                    assertTrue(staged.canExecute())
                    assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(staged.toPath()))
                    assertArrayEquals(context.assets.open("guest/glibc/$client").use { it.readBytes() },staged.readBytes())
                }
                assertFalse(File(dir,"cutefish-store.py").exists())
                assertFalse(File(dir,"cutefish-chromium.py").exists())
                for((name,asset) in listOf("luminux-browser" to "cutefish-chromium.py","luminux-store" to "cutefish-store.py",
                    "luminux-reef" to "cutefish-reef.py",
                    "artcraft.py" to "artcraft.py",
                    "reaper_store.py" to "reaper_store.py","luminux-reaper-runtime" to "reaper_runtime.py",
                    "artcraft_launch.py" to "artcraft_launch.py",
                    "artcraft_delivery.py" to "artcraft_delivery.py",
                    "deb_installer.py" to "deb_installer.py",
                    "luminux-windows" to "cutefish-windows.py")) {
                    val staged=File(dir,name)
                    if(item.hasCutefishStore()) {
                        assertTrue(staged.canExecute())
                        assertArrayEquals(context.assets.open(asset).use { it.readBytes() },staged.readBytes())
                        if(name=="deb_installer.py" || name=="artcraft_delivery.py") assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(staged.toPath()))
                    } else assertFalse(staged.exists())
                }
                val script=File(dir,"desktop.sh").readLines()
                assertTrue("native_cutefish=$flag" in script)
                val trusted=item.hasCutefishStore() && options.cutefishServices
                assertTrue("export LUMINUX_CATALOG_INSTALL=${if(trusted) 1 else 0}" in script)
                assertFalse(script.any { "LUMINUX_T3_WINDOW=" in it || "LUMINUX_AI_BROWSER=" in it || "LUMINUX_KVM=" in it })
                assertFalse(File(dir,"kvm_session.py").exists())
                assertFalse(File(dir,"coding-runtime/kvm-device.so").exists())
                val export="export LUMINUX_DARLING_PROOT="+(if(mapped) "1" else "0")
                assertTrue(export in script)
                assertTrue(export in command.args.last().lines())
                val route=if(options.nativeCutefish && options.cutefishDirect) "on" else "off"
                assertTrue("cutefish_direct=$route" in script)
                assertTrue("refresh=120" in script)
                assertTrue((if(options.zink) "zink=on" else "zink=off") in script)
                val executable=File(dir,"cutefish-compositor")
                if(flag=="off") assertFalse(executable.exists())
                else {
                    assertTrue(executable.isFile && executable.canExecute())
                    executable.inputStream().use {
                        assertEquals(0x7F454C46,java.io.DataInputStream(it).readInt())
                    }
                }
            }
            verify(defaults,"off")
            val assets=File(bundle,"share/cutefish-compositor/shell")
            check(assets.mkdirs())
            assertThrows(IllegalStateException::class.java) {
                plan(context,item,Task.DESKTOP,"",defaults.copy(nativeCutefish=true))
            }
            check(File(assets,"application-missing.svg").createNewFile())
            assertFalse(item.hasCutefishStore())
            verify(defaults.copy(nativeCutefish=true),"on")
            check(File(bundle,"bin/luminux-store").createNewFile())
            assertFalse(item.hasCutefishStore())
            val db=File(root,"opt/luminux-cutefish/current/store/debian.sqlite3")
            check(db.parentFile!!.mkdirs() && db.createNewFile())
            assertFalse(item.hasCutefishStore())
            val launcher=File(bundle,"bin/luminux-chromium")
            Files.createSymbolicLink(launcher.toPath(),db.toPath())
            assertFalse(item.hasCutefishStore())
            check(launcher.delete() && launcher.createNewFile())
            assertFalse(item.hasCutefishStore())
            val browser=File(bundle,"bin/luminux-browser")
            Files.createSymbolicLink(browser.toPath(),launcher.toPath())
            assertFalse(item.hasCutefishStore())
            check(browser.delete() && browser.createNewFile())
            assertTrue(item.hasCutefishStore())
            Files.delete(launcher.toPath())
            assertFalse(item.hasCutefishStore())
            val experiment=defaults.copy(darlingProot=true)
            val passwd=File(root,"etc/passwd")
            val account="root:x:0:0:root:/root:/bin/sh\nluminux:x:1000:1000::/home/luminux:/bin/sh\n"
            passwd.writeText(account)
            verify(experiment,"off") // No Store, even with a valid account and a saved preference.
            check(launcher.createNewFile())
            passwd.appendText("other:x:${android.os.Process.myUid()}:1000:Other:/:/bin/sh\n")
            verify(experiment,"off") // UID conflict falls back to the stable pair.
            passwd.writeText(account)
            verify(defaults.copy(cutefishServices=false),"off")
            verify(experiment,"off",mapped=true)
            verify(experiment.copy(nativeCutefish=true),"on",mapped=true)
            verify(defaults.copy(nativeCutefish=true,zink=false),"on")
            verify(defaults.copy(nativeCutefish=true,cutefishDirect=false,direct=true),"on")
            verify(defaults,"off")
            for((system,options) in listOf(
                item.copy(digest="imported") to experiment.copy(importProfile=DesktopProfile.DEBIAN),
                item to experiment.copy(environment=DesktopEnvironment.LXQT,wayland=true)
            )) {
                val command=plan(context,system,Task.DESKTOP,"",options)
                verifyProot(command)
                assertEquals("1000:1000",command.args[command.args.indexOf("-i")+1])
                assertTrue("export LUMINUX_DARLING_PROOT=0" in command.args.last().lines())
                assertFalse(File(checkNotNull(command.screen),"passwd").exists())
            }
            val shell=plan(context,item,Task.SHELL,"",experiment)
            verifyProot(shell)
            assertEquals(listOf("/bin/sh","-i"),shell.args.takeLast(2))
            assertFalse("-i" in shell.args.dropLast(2) || "-0" in shell.args)
            File(root,"etc/passwd").writeText("root:x:0:0:root:/root:/bin/sh\n")
            val rooted=item.copy(mode=Mode.CHROOT)
            for(env in listOf(DesktopEnvironment.CUTEFISH,DesktopEnvironment.LXQT)) {
                val options=experiment.copy(mode=Mode.CHROOT,environment=env,wayland=true)
                val command=plan(context,rooted,Task.DESKTOP,"",options)
                try {
                    verifyDarwinTools(checkNotNull(command.screen))
                    assertFalse("LUMINUX_DARLING_PROOT" in File(command.screen,"desktop.sh").readText())
                    val action=if(env==DesktopEnvironment.CUTEFISH) "desktop-browser" else "desktop"
                    assertTrue(" $action " in command.args.last())
                    assertEquals(env==DesktopEnvironment.CUTEFISH,File(checkNotNull(command.screen),"cutefish-filemanager").canExecute())
                    assertEquals(env==DesktopEnvironment.CUTEFISH,File(checkNotNull(command.screen),"cutefish-system-monitor").canExecute())
                } finally { command.lease?.close() }
            }
        } finally { removeTree(short) }
    }

    @Test fun installAndSetupKeepTheCopyFallbackInsideGuestDpkg() {
        val context=packageContext()
        for(image in images.filter { it.profile==DesktopProfile.DEBIAN || it.profile==DesktopProfile.UBUNTU }) {
            for(mode in Mode.entries) {
                val folder=File(context.filesDir,"install-${image.name}-$mode")
                check(File(folder,"rootfs/etc").mkdirs())
                val item=Installed(folder,image.name,mode,0,image.sha)
                for(task in listOf(Task.INSTALL,Task.SETUP)) {
                    val command=plan(context,item,task,"nano git")
                    val stage=checkNotNull(command.aptStage)
                    try {
                        assertEquals(Mode.PROOT,command.mode)
                        assertTrue("${stage.path}:/tmp" in command.args)
                        assertFalse(File(stage,"cutefish-store.py").exists())
                        assertFalse(File(stage,"cutefish-chromium.py").exists())
                        assertFalse(command.env.any { it.startsWith("LD_PRELOAD=") || it.startsWith("APT_CONFIG=") })
                        val script=command.args.last()
                        assertFalse("include_windows=on" in script.lines())
                        assertTrue(script.contains("install_apt()"))
                        if(task==Task.INSTALL) assertTrue(script.endsWith("\ninstall_apt nano git"))
                        else assertTrue(script.contains("install_apt --no-install-recommends"))
                    } finally {
                        removeTree(stage)
                    }
                }
            }
        }
    }

    @Test fun storeUsesOneLiteralDebianNameAndRootlessMaintenanceInBothModes() {
        val context=packageContext()
        for(mode in Mode.entries) {
            val folder=File(context.filesDir,"catalog-install-$mode")
            check(File(folder,"rootfs/etc").mkdirs())
            val item=Installed(folder,"Debian",mode,0,cutefishBase.sha)
            val options=LaunchOptions(Mode.PROOT,environment=DesktopEnvironment.CUTEFISH)
            val pkg="libstdc++6"
            val command=plan(context,item,Task.INSTALL,"",options.copy(darlingProot=true),storeOp="install-$pkg")
            try {
                verifyProot(command)
                assertTrue("-0" in command.args)
                val rootAt=command.args.indexOf("-r")
                assertTrue(rootAt>=0)
                assertEquals(File(folder,"rootfs").path,command.args[rootAt+1])
                assertEquals(listOf("luminux-store","install-$pkg"),command.args.takeLast(2))
                val script=command.args.dropLast(2).last()
                assertTrue(script.endsWith(storePackageScript))
                assertFalse(script.contains(pkg))
                assertTrue(script.contains("--no-remove"))
                assertTrue(script.contains("--no-install-recommends"))
                assertTrue(script.contains("install_store_package()"))
                assertTrue(script.endsWith("live_store \"\$1\""))
                assertTrue(File(command.aptStage,"cutefish-store.py").length()>0)
                assertFalse(File(command.aptStage,"artcraft.py").exists())
                assertFalse(File(command.aptStage,"deb_installer.py").exists())
            } finally { removeTree(checkNotNull(command.aptStage)) }
            val craft=plan(context,item,Task.INSTALL,"",options,storeOp="install-artcraft-photocraft")
            try {
                verifyProot(craft)
                val worker=File(craft.aptStage,"artcraft.py")
                assertArrayEquals(context.assets.open("artcraft.py").use { it.readBytes() },worker.readBytes())
                assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(worker.toPath()))
                assertEquals(listOf("luminux-store","install-artcraft-photocraft"),craft.args.takeLast(2))
            } finally { removeTree(checkNotNull(craft.aptStage)) }
            val op="install-debfile-"+"fb".repeat(32)
            val local=plan(context,item,Task.INSTALL,"",options,storeOp=op)
            try {
                verifyProot(local)
                assertNull(local.applyPackages)
                assertNull(local.lease)
                val worker=File(local.aptStage,"deb_installer.py")
                assertArrayEquals(context.assets.open("deb_installer.py").use { it.readBytes() },worker.readBytes())
                assertFalse(OWNER_WRITE in Files.getPosixFilePermissions(worker.toPath()))
                assertEquals(listOf("luminux-store",op),local.args.takeLast(2))
                assertFalse(local.args.dropLast(2).last().contains(op))
            } finally { removeTree(checkNotNull(local.aptStage)) }
            assertThrows(IllegalArgumentException::class.java) {
                plan(context,item,Task.INSTALL,"",options,storeOp="install-nano git")
            }
            assertThrows(IllegalArgumentException::class.java) {
                plan(context,item.copy(digest=images[0].sha),Task.INSTALL,"",options,storeOp="check")
            }
            assertThrows(IllegalArgumentException::class.java) {
                plan(context,item.copy(digest="unknown"),Task.INSTALL,"",options,storeOp="update")
            }
        }
    }

    @Test fun nativeRefreshAndStoreDownloadsRequireApprovalAndEachUseAFreshStage() {
        val context=packageContext()
        val folder=File(context.filesDir,"native-packages")
        check(File(folder,"rootfs/etc").mkdirs())
        File(folder,"rootfs/etc/passwd").writeText("root:x:0:0:root:/root:/bin/sh\n")
        val item=Installed(folder,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val options=LaunchOptions(Mode.CHROOT,environment=DesktopEnvironment.CUTEFISH,nativeApt=true)
        val stages=mutableSetOf<File>()
        for(op in listOf(null,"check","install-libstdc++6")) {
            val task=if(op==null) Task.REFRESH else Task.INSTALL
            val cmd=plan(context,item,task,"",options,storeOp=op)
            val dir=checkNotNull(cmd.aptStage)
            try {
                assertEquals(Mode.CHROOT,cmd.mode)
                assertNull(cmd.screen)
                assertTrue(checkNotNull(cmd.lease).channel.isOpen)
                assertTrue(stages.add(dir))
                assertEquals(context.cacheDir,dir.parentFile)
                val id=java.util.UUID.fromString(dir.name.removePrefix("apt-"))
                assertEquals("su",cmd.args.first())
                assertTrue(" apt " in cmd.args.last() && cmd.args.last().endsWith(" $id"))
                assertFalse(cmd.env.any { it.startsWith("PROOT_") })
                val script=File(dir,"apt-prepare.sh").readText()
                if(op==null) assertTrue(script.contains("\nrefresh_apt\n"))
                else {
                    assertEquals(op,File(dir,"apt-operation").readText())
                    assertFalse(cmd.args.last().contains(op))
                }
                if(op=="install-libstdc++6") {
                    assertTrue(script.startsWith("set -eu"))
                    assertFalse(script.contains("libstdc++6"))
                    val apply=checkNotNull(cmd.applyPackages)
                    verifyProot(apply)
                    assertEquals(dir,apply.aptStage)
                    assertTrue(apply.args.dropLast(2).last().startsWith("luminux_phase=apply\n"))
                    assertTrue("-0" in apply.args && apply.args.last()==op)
                    for(failure in listOf(125,101,100,0)) {
                        val phases=mutableListOf<Mode>()
                        val result=kotlinx.coroutines.runBlocking {
                            executeStorePlan(cmd) { phase ->
                                phases.add(phase.mode)
                                if(phase===cmd) failure else 109
                            }
                        }
                        assertEquals(if(failure==0) 109 else failure,result)
                        assertEquals(if(failure==0) listOf(Mode.CHROOT,Mode.PROOT) else listOf(Mode.CHROOT),phases)
                    }
                } else assertNull(cmd.applyPackages)
            } finally { cmd.lease?.close(); removeTree(dir) }
        }
        assertThrows(IllegalArgumentException::class.java) {
            plan(context,item.copy(mode=Mode.PROOT),Task.REFRESH,"",options)
        }
        assertThrows(IllegalArgumentException::class.java) {
            plan(context,item,Task.REFRESH,"",options.copy(mode=Mode.PROOT))
        }
        for(op in listOf("update","debian-update","install-debfile-"+"ab".repeat(32),
            "install-artcraft-photocraft","install-brave-browser","install-hangover-wine",
            "install-cutefish-reef","install-luminux-kvm","install-luminux-coding-deps","install-x;id")) {
            assertThrows(IllegalArgumentException::class.java) {
                plan(context,item,Task.INSTALL,"",options,storeOp=op)
            }
        }
        val manager=GuestRuntime(folder,context.cacheDir)
        val id=java.util.UUID.randomUUID()
        assertThrows(IllegalArgumentException::class.java) { manager.chroot(folder,"apt") }
        assertThrows(IllegalArgumentException::class.java) { manager.chroot(folder,"apt",id,RenderNode.FIRST) }
        assertThrows(IllegalArgumentException::class.java) { manager.chroot(folder,"apt",id,home=id) }
    }

    @Test fun refreshUsesThePackagedGuestHelperInBothModes() {
        val context=packageContext()
        for(image in images.filter { it.profile==DesktopProfile.DEBIAN || it.profile==DesktopProfile.UBUNTU }) {
            for(mode in Mode.entries) {
                val folder=File(context.filesDir,"${image.name}-$mode")
                check(File(folder,"rootfs/etc").mkdirs())
                val item=Installed(folder,image.name,mode,0,image.sha)
                val command=plan(context,item,Task.REFRESH,"")
                val stage=checkNotNull(command.aptStage)
                try {
                    assertEquals(Mode.PROOT,command.mode)
                    assertTrue("-0" in command.args)
                    assertTrue("${stage.path}:/tmp" in command.args)
                    assertFalse(File(stage,"luminux-apt.so").exists())
                    val script=command.args.last()
                    assertTrue(script.contains("refresh_apt()"))
                    assertTrue(script.trimEnd().endsWith("\nrefresh_apt"))
                    // The common helper defines live_store, but ordinary
                    // refresh must execute only the distribution refresh.
                    val helper=context.assets.open("apt.sh").bufferedReader().use { it.readText() }
                    assertEquals(helper+"\nrefresh_apt",script)
                    assertFalse(File(stage,"cutefish-store.py").exists())
                    assertFalse(script.contains("Check-Valid-Until=false"))
                } finally {
                    removeTree(stage)
                }
            }
        }
    }
}
