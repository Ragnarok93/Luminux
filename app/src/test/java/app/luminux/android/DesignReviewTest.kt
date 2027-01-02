package app.luminux.android

import androidx.activity.compose.setContent
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.compose.ui.test.*
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.dp
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w412dp-h892dp-xhdpi")
class DesignReviewTest {
    @get:Rule val ui = createAndroidComposeRule<MainActivity>()

    private fun reviewLapdock(wide:Boolean) {
        val inputs=if(wide) listOf(
            DockSource("keys","USB Keyboard",BatteryReading(87,1)),
            DockSource("pointer","Touchpad",null)) else emptyList()
        var saved=""
        ui.runOnIdle { ui.activity.setContent {
            val density=androidx.compose.ui.platform.LocalDensity.current
            androidx.compose.runtime.CompositionLocalProvider(
                androidx.compose.ui.platform.LocalDensity provides androidx.compose.ui.unit.Density(density.density,if(wide) 1.4f else 1f)
            ) {
                androidx.compose.material3.MaterialTheme(colorScheme=if(wide) androidx.compose.material3.darkColorScheme()
                    else androidx.compose.material3.lightColorScheme()) {
                    LapdockPicker(inputs,DOCK_AUTO,false,true,{},{}) { saved=it }
                }
            }
        } }
        ui.onNodeWithText("Lapdock battery").assertIsDisplayed()
        if(wide) ui.onNodeWithText("USB Keyboard").performScrollTo().performClick()
        else ui.onNodeWithText("Android is not reporting",substring=true).assertIsDisplayed()
        screen(if(wide) "lapdock-wide" else "lapdock-phone",true)
        if(!wide) ui.onNodeWithText("Phone only").performScrollTo().performClick()
        ui.onNodeWithText("Save").performClick()
        ui.runOnIdle { check(saved==if(wide) "keys" else DOCK_OFF) }
    }
    @Test fun compactLapdock() = reviewLapdock(false)
    @Test @Config(sdk=[35], qualifiers="w1280dp-h800dp-land-mdpi")
    fun wideLapdock() = reviewLapdock(true)

    private fun reviewMove(dark:Boolean) {
        val move=HomeMoveControl()
        val item=Installed(File(ui.activity.filesDir,"linux-transfer"),"CutefishOS preview · Debian 13",Mode.CHROOT,0,images[1].sha)
        repeat(8) { move.scan(128L*MIB) }
        move.begin()
        repeat(8) { move.copied(128L*MIB,true) }
        repeat(4) { move.verified(128L*MIB,true) }
        ui.runOnIdle { ui.activity.setContent {
            val density=androidx.compose.ui.platform.LocalDensity.current
            androidx.compose.runtime.CompositionLocalProvider(
                androidx.compose.ui.platform.LocalDensity provides androidx.compose.ui.unit.Density(density.density,if(dark) 1.4f else 1f)
            ) {
                androidx.compose.material3.MaterialTheme(colorScheme=if(dark) androidx.compose.material3.darkColorScheme()
                    else androidx.compose.material3.lightColorScheme()) {
                    HomeMoveDialog(item,move) {}
                }
            }
        } }
        ui.onNodeWithText("75%").assertIsDisplayed()
        ui.onNodeWithText("4 of 8 items verified",substring=true).assertExists()
        screen(if(dark) "home-move-wide" else "home-move-phone",true)
        ui.onNodeWithText("Cancel move").performScrollTo().performClick()
        ui.runOnIdle { check(move.cancelRequested) }
    }
    @Test fun compactHomeTransfer() = reviewMove(false)

    @Test @Config(sdk=[35], qualifiers="w1280dp-h800dp-land-mdpi")
    fun wideHomeTransfer() = reviewMove(true)

    private fun screen(name: String, dialog: Boolean = false) {
        ui.waitForIdle()
        ui.runOnIdle {
            val view = if (dialog) requireNotNull(org.robolectric.shadows.ShadowDialog.getLatestDialog().window).decorView
                       else ui.activity.window.decorView
            val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
            view.draw(Canvas(bitmap))
            val dir = File("build/review").apply { mkdirs() }
            File(dir, "$name.png").outputStream().use {
                check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, it))
            }
            bitmap.recycle()
        }
    }

    @Test
    @Config(sdk=[35], qualifiers="w892dp-h412dp-land-xhdpi")
    fun landscapeKeepsPowerOutsideDesktopAndConfirmsShutdown() {
        val activity=ui.activity
        var devices=0
        val monitor=KeyboardMonitor(activity.window) { devices>0 }
        val flag=android.view.WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM
        val folder=File(activity.filesDir,"linux-landscape").apply { mkdirs() }
        val lease=holdSession(folder)
        lateinit var console:Console
        val item=Installed(folder,"Alpine Linux",Mode.CHROOT,0,images.first().sha)
        ui.runOnIdle {
            val size=Resolution.HD.standard
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),folder,Mode.CHROOT,size,lease))
            val image=Bitmap.createBitmap(size.width,size.height,Bitmap.Config.ARGB_8888)
            image.eraseColor(android.graphics.Color.BLUE)
            checkNotNull(console.desktop).frame=image
            activity.setContent {
                androidx.compose.runtime.CompositionLocalProvider(LocalPhysicalKeyboard provides monitor.connected) {
                    androidx.compose.material3.MaterialTheme { Workspace(console) }
                }
            }
        }
        ui.onNodeWithText("Stop").assertDoesNotExist()
        fun verifyBounds() {
            ui.runOnIdle {
                val root=activity.window.decorView
                fun find(view:android.view.View):GuestScreen? {
                    if(view is GuestScreen) return view
                    if(view is android.view.ViewGroup) for (i in 0 until view.childCount) {
                        find(view.getChildAt(i))?.let { return it }
                    }
                    return null
                }
                val screen=checkNotNull(find(root))
                check(root.width>root.height)
                check(screen.width==root.width && screen.height==root.height) {
                    "Landscape desktop ${screen.width}x${screen.height} in ${root.width}x${root.height}"
                }
            }
        }
        verifyBounds()
        screen("12-landscape-controls")
        ui.onNodeWithContentDescription("Quick settings").assertDoesNotExist()
        val power=ui.onNodeWithContentDescription("End session")
        val root=ui.onRoot().fetchSemanticsNode().boundsInRoot
        val imageRight=(root.width+root.height*16f/9)/2
        val toolbar=ui.onNodeWithContentDescription("Show session controls")
        val gpu=ui.onNodeWithText("GPU")
        val keyboard=ui.onNodeWithContentDescription("Show keyboard")
        for(button in listOf(toolbar,keyboard,gpu,power)) {
            check(button.assertIsDisplayed().fetchSemanticsNode().boundsInRoot.left>=imageRight)
        }
        keyboard.performClick()
        ui.runOnIdle { devices=1; monitor.onInputDeviceAdded(1) }
        keyboard.assertDoesNotExist()
        ui.runOnIdle { devices=0; monitor.onInputDeviceRemoved(1) }
        keyboard.assertIsDisplayed()
        // The test must be accessible from a running desktop with no Back event.
        gpu.performClick()
        ui.onNodeWithText("Linux Vulkan").assertIsDisplayed()
        ui.onNodeWithText("Show Vulkan cube").assertIsDisplayed().assertIsNotEnabled()
        ui.runOnIdle {
            checkNotNull(console.media).applyGraphicsReport(
                "disabled\nllvmpipe\nXvnc\nsoftware-disabled\nllvmpipe, type: Cpu\nprivate\ngears",true)
        }
        ui.onNodeWithText("Show Vulkan cube").assertIsDisplayed().assertIsEnabled().performClick()
        val request=File(folder,"test-vulkan-1.request")
        ui.waitUntil(5000) { request.exists() }
        ui.onNodeWithText("Session details").assertIsDisplayed()
        ui.onNodeWithText("Starting cube…").assertIsDisplayed()
        check(request.renameTo(File(folder,"test-vulkan-1.failed")))
        ui.waitUntil(5000) { checkNotNull(console.media).demoReady }
        ui.onNodeWithText("vkcube failed in Linux. Check the session log.").assertExists()
        ui.onNodeWithText("Show Vulkan cube").performClick()
        val retry=File(folder,"test-vulkan-2.request")
        ui.waitUntil(5000) { retry.exists() }
        check(retry.renameTo(File(folder,"test-vulkan-2.running")))
        val link=checkNotNull(console.desktop)
        ui.waitUntil(5000) { link.demoMotion!=null }
        val motion=checkNotNull(link.demoMotion)
        val pixels=IntArray(128*128)
        repeat(4) { motion.observe(pixels,128) }
        ui.onNodeWithText("Session details").assertIsDisplayed()
        check(!checkNotNull(console.media).demoRunning)
        ui.onNodeWithContentDescription("Copy test results").assertIsDisplayed().performClick()
        ui.runOnIdle {
            val clipboard=activity.getSystemService(android.content.ClipboardManager::class.java)
            val results=checkNotNull(clipboard.primaryClip).getItemAt(0).text.toString()
            check("CPU rendering" in results && "1280x720" in results && "llvmpipe" !in results)
        }
        for(color in listOf(0xff0000,0x00ff00,0x0000ff)) {
            pixels.fill(color)
            motion.observe(pixels,128)
        }
        ui.waitUntil(5000) { checkNotNull(console.media).demoRunning }
        ui.waitForIdle()
        ui.onNodeWithText("Session details").assertDoesNotExist()
        ui.onNodeWithText("Stop").assertDoesNotExist()
        ui.runOnIdle {
            check(console.showDesktop && !console.ending && lease.channel.isOpen)
            check(!checkNotNull(console.media).demoReady)
        }
        ui.onNodeWithText("Desktop · ",substring=true).assertIsDisplayed()
        check(File(folder,"test-vulkan-2.running").renameTo(File(folder,"test-vulkan-2.done")))
        ui.waitUntil(5000) { checkNotNull(console.media).demoReady }
        toolbar.performClick()
        ui.onNodeWithText("Stop").assertIsDisplayed()
        gpu.assertIsDisplayed().performClick()
        ui.onNodeWithText("Session details").assertIsDisplayed()
        ui.onNodeWithText("Auto").performScrollTo().assertIsSelected()
        ui.onNodeWithText("60").performScrollTo().assertIsDisplayed().assertIsEnabled().performClick().assertIsSelected()
        ui.runOnIdle { check(link.fpsLimit==60) }
        ui.onNodeWithText("Auto").performScrollTo().assertIsDisplayed().performClick().assertIsSelected()
        ui.onNodeWithText("Show desktop FPS").performScrollTo().performClick().assertIsOn()
        ui.onNodeWithText("Show OpenGL gears").performScrollTo().assertIsEnabled().performClick()
        val gears=File(folder,"test-opengl-3.request")
        ui.waitUntil(5000) { gears.exists() }
        ui.onNodeWithText("Show Vulkan cube").assertIsNotEnabled()
        check(gears.renameTo(File(folder,"test-opengl-3.failed")))
        ui.waitUntil(5000) { checkNotNull(console.media).demoReady }
        ui.onNodeWithText("glxgears failed in Linux. Check the session log.").assertExists()
        ui.onNodeWithText("Done").performClick()
        ui.onNodeWithContentDescription("Full screen").performClick()
        verifyBounds()
        power.performClick()
        ui.onNodeWithText("End session?").assertIsDisplayed()
        ui.onNodeWithText("Cancel").performClick()
        ui.runOnIdle { check(!console.ending && lease.channel.isOpen) }
        ui.runOnIdle { activity.onBackPressedDispatcher.onBackPressed() }
        ui.onNodeWithText("Stop").assertIsDisplayed()
        keyboard.assertIsDisplayed().performClick()
        ui.runOnIdle {
            devices=1
            monitor.onInputDeviceAdded(7)
            check((activity.window.attributes.flags and flag)!=0)
        }
        keyboard.assertDoesNotExist()
        ui.runOnIdle {
            devices=2
            monitor.onInputDeviceAdded(8)
            devices=1
            monitor.onInputDeviceRemoved(7)
            check(monitor.connected)
        }
        keyboard.assertDoesNotExist()
        ui.runOnIdle {
            devices=0
            monitor.onInputDeviceChanged(8)
            check((activity.window.attributes.flags and flag)==0)
        }
        keyboard.assertIsDisplayed().performClick()
        ui.onNodeWithContentDescription("Full screen").performClick()
        ui.onNodeWithText("Stop").assertDoesNotExist()
        verifyBounds()
        ui.runOnIdle { console.desktopRequest("graphics");check(!console.confirmEnd) }
        ui.runOnIdle { console.desktopRequest("end-session.request") }
        ui.onNodeWithText("End session?").assertIsDisplayed()
        ui.onNodeWithText("End session").performClick()
        ui.runOnIdle { check(console.ending && !lease.channel.isOpen) }
    }

    @Test fun pacingComparisonNeedsVerifiedNativeComposition() {
        val activity=ui.activity
        val folder=File(activity.filesDir,"linux-pacing").apply { mkdirs() }
        val item=Installed(folder,"Alpine Linux",Mode.CHROOT,0,images.first().sha)
        val report="zink\nMesa Zink\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\n"
        lateinit var console:Console
        ui.runOnIdle {
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),folder,
                Mode.CHROOT,lease=holdSession(folder),gpu=true,wayland=true))
            checkNotNull(console.desktop).frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
            checkNotNull(console.media).applyGraphicsReport(report+"pixman\nwayland\nshm",true)
            activity.setContent { androidx.compose.material3.MaterialTheme { Workspace(console) } }
        }
        ui.onNodeWithText("GPU").performClick()
        ui.onNodeWithText("Compare cube pacing").assertDoesNotExist()
        ui.onNodeWithText("Show Vulkan cube").assertIsDisplayed().assertIsEnabled()
        ui.runOnIdle { checkNotNull(console.media).applyGraphicsReport(report+"vulkan\nwayland\ndmabuf",true) }
        // The primary action remains visible even after scrolling away from Vulkan.
        ui.onNodeWithText("Show Vulkan cube").performScrollTo().assertIsDisplayed().assertIsEnabled()
        ui.onNodeWithText("Show desktop FPS").performScrollTo()
        ui.onNodeWithText("Compare cube pacing").assertIsDisplayed().assertIsEnabled().performClick()
        ui.waitUntil(5000) { File(folder,"test-vulkan-fifo-1.request").isFile }
        ui.onNodeWithText("Comparing 1 of 3").assertIsDisplayed().assertIsNotEnabled()
        ui.onNodeWithText("Show Vulkan cube").assertIsNotEnabled()
        ui.onNodeWithText("Done").performClick()
        ui.runOnIdle { console.stop() }
    }

    @Test
    @Config(sdk=[35], qualifiers="w892dp-h412dp-land-xhdpi")
    fun cutefishQuickSettingsUsesThePhoneSideMargin() {
        val activity=ui.activity
        val folder=File(activity.filesDir,"cutefish-phone").apply { mkdirs() }
        val item=Installed(folder,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        lateinit var console:Console
        ui.runOnIdle {
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),folder,
                Mode.CHROOT,lease=holdSession(folder),wayland=true,nativeCutefish=true,
                profile=DesktopProfile.DEBIAN,environment=DesktopEnvironment.CUTEFISH))
            val frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
            frame.eraseColor(android.graphics.Color.BLUE)
            checkNotNull(console.desktop).frame=frame
            activity.setContent { androidx.compose.material3.MaterialTheme { Workspace(console) } }
        }
        val quick=ui.onNodeWithContentDescription("Quick settings")
        val root=ui.onRoot().fetchSemanticsNode().boundsInRoot
        val bounds=quick.assertIsDisplayed().assertHasClickAction().assertWidthIsAtLeast(48.dp)
            .assertHeightIsAtLeast(48.dp).fetchSemanticsNode().boundsInRoot
        check(bounds.left>=(root.width+root.height*16f/9)/2)
        screen("cutefish-phone-controls")
        quick.performClick()
        quick.assertDoesNotExist()
        ui.onNodeWithContentDescription("Show keyboard").assertIsDisplayed()
        ui.onNodeWithText("GPU").assertIsDisplayed()
        ui.onNodeWithText("Stop").assertIsDisplayed()
        ui.onNodeWithContentDescription("Full screen").performClick()
        quick.assertIsDisplayed()
        ui.runOnIdle { console.cutefishStalled=true }
        quick.assertDoesNotExist()
        ui.onNodeWithText("Cutefish stopped updating",substring=true).assertIsDisplayed()
        ui.onNodeWithText("Stop").performClick()
        ui.onNodeWithText("Cancel").performClick()
        ui.runOnIdle { check(!console.ending); console.cutefishStalled=false }
        quick.assertIsDisplayed()
        ui.runOnIdle { console.stop() }
    }

    @Test fun nativeCutefishSeparatesOuterGpuProbesFromTheNestedShell() {
        val activity=ui.activity
        val folder=File(activity.filesDir,"linux-native-cutefish").apply { mkdirs() }
        val item=Installed(folder,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val report="zink\nMesa Zink\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\nvulkan\nwayland\ndmabuf"
        lateinit var console:Console
        ui.runOnIdle {
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),folder,
                Mode.CHROOT,lease=holdSession(folder),gpu=true,audio=true,wayland=true,refresh=120,
                environment=DesktopEnvironment.CUTEFISH,profile=DesktopProfile.DEBIAN,nativeCutefish=true))
            val link=checkNotNull(console.desktop)
            link.frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
            val media=checkNotNull(console.media)
            media.applyGraphicsReport(report,true)
            check(!media.cubeReady && !media.gearsReady && !media.demoReady)
            check("Renderer pending" in media.testSummary(link.size,"test"))
            media.applyShellReport("zink\nverified\nZink RADV Xclipse /private/session\n120\n")
            val stats=checkNotNull(cutefishStats("90\n10\n9\n1152000\n9216000\n4\n800\n6200\n2\n"))
            link.noteCapturePath(WaylandCapturePath.CUTEFISH_DIRECT)
            val browser=checkNotNull(BrowserReport.parse("brave normal vulkan shared\n"))
            val accelerated=media.testSummary(link.size,"test",90,stats,link.capturePath,browser)
            check("Last browser launch · Brave · Shared Android process IDs · Sandbox requested" in accelerated)
            check("ANGLE Vulkan requested for WebGL" in accelerated && "chrome://gpu" in accelerated)
            check("Display statistics · Direct Cutefish frames" in accelerated)
            check("0.20 ms draw · 1.55 ms readback · 4 timed · 2 deferred" in accelerated)
            check("Display statistics · Outer labwc" !in accelerated)
            check("Nested Wayland · GPU verified · Mesa Zink" in accelerated)
            check("120 Hz startup · 90 Hz requested" in accelerated)
            check("Cutefish clock · 90 Hz · 10 frames submitted" in accelerated)
            check("Cutefish GL readback · 12.5% of full frames · 9/10 partial" in accelerated)
            check("/private/session" !in accelerated)
            media.applyShellReport("zink\nsynchronized\nZink RADV Xclipse\n120\n")
            val summary=media.testSummary(link.size,"test",120,capturePath=WaylandCapturePath.WLR_FALLBACK)
            check("Display statistics · Outer labwc session" in summary)
            check("Nested Wayland · GPU verified · Mesa Zink over Vulkan · Synchronized retry" in summary)
            check("Cutefish GL readback" !in summary)
            check("Outer labwc · Native Wayland Vulkan · GPU verified" in summary)
            check("Outer labwc · Xwayland OpenGL · GPU verified" in summary)
            check("Cube · Not run" !in summary && "Gears · Not run" !in summary)
            activity.setContent { androidx.compose.material3.MaterialTheme { Workspace(console) } }
        }
        ui.onNodeWithText("GPU").assertDoesNotExist()
        ui.onNodeWithContentDescription("Show session controls").assertDoesNotExist()
        val root=ui.onRoot().fetchSemanticsNode().boundsInRoot
        val quick=ui.onNodeWithContentDescription("Quick settings")
        check(quick.assertIsDisplayed().fetchSemanticsNode().boundsInRoot.top>=(root.height+root.width*9f/16)/2)
        quick.performClick()
        quick.assertDoesNotExist()
        ui.onNodeWithText("GPU").performClick()
        ui.onNodeWithText("Mesa Zink over Vulkan · Synchronized retry",substring=true).assertIsDisplayed()
        ui.onNodeWithText("Display statistics · Direct Cutefish frames").performScrollTo().assertIsDisplayed()
        ui.runOnIdle { checkNotNull(console.desktop).noteCapturePath(WaylandCapturePath.WLR_FALLBACK) }
        ui.onNodeWithText("Wi-Fi").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Bluetooth").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Display statistics · Outer labwc session").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Outer labwc · Native Wayland Vulkan").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Compare cube pacing").assertDoesNotExist()
        ui.onNodeWithText("Show Vulkan cube").assertDoesNotExist()
        ui.onNodeWithText("Show OpenGL gears").assertDoesNotExist()
        ui.onNodeWithText("Rerun desktop setup to add the OpenGL test.").assertDoesNotExist()
        ui.onNodeWithText("Cutefish and display FPS limit").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Play test sound").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Done").performClick()
        ui.runOnIdle { console.stop() }
    }

    @Test fun cutefishCannotOpenHostPromptsOrReplayRequestsOnResume() {
        val activity=ui.activity
        val folder=File(activity.filesDir,"linux-fish-requests").apply { mkdirs() }
        val item=Installed(folder,"Debian",Mode.CHROOT,0,cutefishBase.sha)
        val lease=holdSession(folder)
        val main=android.os.Handler(android.os.Looper.getMainLooper())
        val marker=File(folder,"luminux-install-kate.request").apply { createNewFile() }
        lateinit var console:Console
        ui.runOnIdle {
            console=Console(activity,item,Task.DESKTOP,Command(listOf("/bin/sh"),emptyList(),folder,
                Mode.CHROOT,lease=lease,wayland=true,
                environment=DesktopEnvironment.CUTEFISH,profile=DesktopProfile.DEBIAN))
            checkNotNull(console.desktop).frame=Bitmap.createBitmap(128,72,Bitmap.Config.ARGB_8888)
            Sessions.live[folder]=console
            Sessions.visible=console
        }
        try {
            val inbox=checkNotNull(console.cutefishInbox)
            fun roundTrip() {
                val epoch=activity.resumeEpoch
                ui.activityRule.scenario.moveToState(androidx.lifecycle.Lifecycle.State.STARTED)
                ui.activityRule.scenario.moveToState(androidx.lifecycle.Lifecycle.State.RESUMED)
                ui.runOnIdle { check(activity.resumeEpoch>epoch && inbox.pending==null) }
            }
            ui.runOnIdle {
                check(!console.desktopServices && console.kvm==null && console.store==null)
                for(file in listOf("browser","brave","t3","auth","ai-chatgpt","wifi","kvm","kvm-show","install-hangover-wine")) {
                    val legacy=File(folder,"luminux-$file.request").apply { createNewFile() }
                    inbox.offer(legacy.name,main)
                }
                inbox.offer(marker.name,main)
                console.desktopRequest("bulk-files.request")
                console.desktopRequest("end-session.request")
            }
            ui.onNodeWithText("Open Android browser?").assertDoesNotExist()
            ui.onNodeWithText("Start the KVM browser?").assertDoesNotExist()
            ui.onNodeWithText("Open T3 Code in Luminux?").assertDoesNotExist()
            ui.onNodeWithText("Install kate?").assertDoesNotExist()
            ui.runOnIdle { check(!console.bulkOpen && !console.confirmEnd && inbox.pending==null) }
            roundTrip()
            ui.runOnIdle {
                Sessions.resume()
                check(Sessions.visible===console && console.showDesktop)
                check(lease.channel.isOpen && !console.ending && console.exit==null && !Sessions.opening)
            }
        } finally {
            ui.runOnIdle {
                Sessions.visible=null
                Sessions.live.remove(folder)
                console.stop()
            }
        }
    }

    @Test fun desktopImeTransmitsCompositionAndEditsOnce() {
        val strokes=mutableListOf<Int>()
        ui.runOnIdle {
            val info=android.view.inputmethod.EditorInfo()
            val input=DesktopInput(ui.activity.window.decorView,info) { strokes.addAll(it.toList()) }
            check(input.setComposingText("h",1))
            check(input.setComposingText("he",1))
            check(input.commitText("hi",1))
            check(input.finishComposingText())
            check(input.commitText(" éλ\t",1))
            check(input.deleteSurroundingText(1,1))
            check(input.performEditorAction(android.view.inputmethod.EditorInfo.IME_ACTION_DONE))
            check(strokes==listOf(104,101,0xff08,105,32,233,0x010003bb,0xff09,0xff08,0xffff,0xff0d))
            input.closeConnection()
            check(!input.commitText("after closing",1))
        }
    }

    @Test fun installedSystemActions() {
        val alpine=Installed(File(ui.activity.filesDir,"linux-123456"),"Alpine Linux",Mode.CHROOT,0,images.first().sha)
        ui.runOnIdle {
            ui.activity.setContent {
                androidx.compose.material3.MaterialTheme { SystemSheet(alpine, {}, {}) }
            }
        }
        ui.onNodeWithText("Open terminal").performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Install LXQt").assertExists()
        ui.onNodeWithText("Start LXQt").assertExists()
        screen("08-system-actions")
        ui.onNodeWithText("Graphics driver").performScrollTo().performClick()
        ui.onNodeWithText("Import ZIP").assertExists()
        ui.onNodeWithText("System Vulkan").performScrollTo().performClick()
        ui.onNodeWithText("System Vulkan").assertExists()
        ui.runOnIdle { check(savedDriver(ui.activity,alpine)==SYSTEM) }
        ui.onNodeWithText("Install packages").performScrollTo().assertIsDisplayed()
            .performSemanticsAction(SemanticsActions.OnClick)
        ui.onNodeWithText("PRoot for maintenance on this installation",substring=true).assertExists()
        ui.onNodeWithText("Your terminal stays in chroot.",substring=true).assertExists()
        ui.onNodeWithText("Continue").assertIsNotEnabled()
        ui.onNode(hasSetTextAction()).performSemanticsAction(SemanticsActions.SetText) {
            it(AnnotatedString("nano git"))
        }
        ui.onNodeWithText("Continue").assertIsEnabled()
        screen("09-package-install")
        ui.onNodeWithContentDescription("Back").performClick()
        ui.onNodeWithText("Open terminal").assertIsDisplayed()
        ui.onNodeWithText("Start LXQt").performScrollTo().performClick()
        ui.onNodeWithText("Native chroot").assertIsSelected()
        ui.onNodeWithText("1080p").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Match landscape screen").assertDoesNotExist()
        ui.onNodeWithText("1920 × 1080  ·  Software rendering").assertExists()
        screen("10-native-chroot")
        ui.onNodeWithText("PRoot compatibility mode").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Native chroot").assertIsNotSelected()
    }

    @Test fun x11PresentationFollowsTheInstallationAndSurvivesDriverChanges() {
        val guest=Installed(File(ui.activity.filesDir,"linux-x11-001"),"Debian",Mode.CHROOT,0,images[1].sha)
        val other=guest.copy(folder=File(ui.activity.filesDir,"linux-x11-002"),driver=SYSTEM)
        val selected=androidx.compose.runtime.mutableStateOf(guest)
        val prefs=ui.activity.getSharedPreferences("desktops",android.content.Context.MODE_PRIVATE)
        val key="x11HardwareFrames-${guest.folder.name}"
        ui.runOnIdle {
            ui.activity.setContent {
                androidx.compose.material3.MaterialTheme { SystemSheet(selected.value, {}, {}) }
            }
        }
        fun setting()=ui.onNodeWithText("X11 direct presentation").performScrollTo()
        fun driver(name:String) {
            ui.onNodeWithText("Graphics driver").performScrollTo().performClick()
            ui.onNodeWithText(name).performScrollTo().performClick()
        }
        setting().assertIsOff().assertIsNotEnabled()
        ui.onNodeWithText("Choose System Vulkan",substring=true).assertIsDisplayed()
        screen("22-x11-driver-hint")
        driver("System Vulkan")
        setting().assertIsEnabled().assertIsOff().performClick().assertIsOn()
        ui.runOnIdle { check(prefs.getBoolean(key,false)) }
        screen("23-x11-installed-setting")
        driver("Android default")
        setting().assertIsNotEnabled().assertIsOff()
        driver("System Vulkan")
        setting().assertIsEnabled().assertIsOn()
        ui.runOnIdle { selected.value=other }
        setting().assertIsEnabled().assertIsOff()
        ui.runOnIdle { selected.value=guest }
        setting().assertIsOn()
        ui.onNodeWithText("Xfce").performScrollTo().performClick()
        ui.onNodeWithText("Start Xfce").performScrollTo().performClick()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.runOnIdle { check(prefs.getBoolean(key,false)) }
        ui.onNodeWithText("Cancel").performClick()
        setting().assertIsOn()
        ui.onNodeWithText("Start Xfce").performScrollTo().performClick()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.onNodeWithContentDescription("Back").performClick()
        setting().assertIsOn()
        ui.runOnIdle { check(prefs.getBoolean(key,false)) }
        setting().performClick().assertIsOff()
        ui.runOnIdle {
            check(!prefs.getBoolean(key,true))
            check(!prefs.contains("hardwareFrames-${guest.folder.name}"))
            check(!prefs.contains("x11HardwareFrames-${other.folder.name}"))
        }
    }

    @Test fun debianXfceUsesTheGuestServerAndKeepsAndroidDriverSelection() {
        val guest=Installed(File(ui.activity.filesDir,"linux-333333"),"Debian",Mode.CHROOT,0,images[1].sha,SYSTEM)
        ui.runOnIdle { ui.activity.setContent { androidx.compose.material3.MaterialTheme { SystemSheet(guest, {}, {}) } } }
        ui.onNodeWithText("Xfce").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Install Xfce").performScrollTo().assertExists()
        ui.onNodeWithText("Start Xfce").performScrollTo().assertIsDisplayed()
        screen("15-debian-xfce")
        ui.onNodeWithText("Start Xfce").performClick()
        ui.onNodeWithText("Native chroot").assertIsSelected()
        ui.onNodeWithText("PRoot compatibility mode").assertExists()
        ui.onNodeWithText("X11").assertIsSelected()
        ui.onNodeWithText("Wayland").assertDoesNotExist()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOff().performClick().assertIsOn()
        ui.onNodeWithText("Send changed regions",substring=true).performScrollTo().assertIsDisplayed()
        screen("20-debian-x11-direct")
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().assertIsOff().performClick().assertIsOn()
        ui.onNodeWithText("Use Zink for OpenGL").performScrollTo().assertIsOn()
        ui.onNodeWithText("Try Vulkan compositor").assertDoesNotExist()
        screen("16-xfce-options")
    }

    @Test fun cutefishPresetExplainsTheDebianBaseAndSeparateNightlySetup() {
        ui.onNodeWithText("Add desktop").performClick()
        ui.onNodeWithText("CutefishOS").performScrollTo().performClick()
        ui.onNodeWithText("This installs a separate Debian 13 base",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("PRoot").assertIsSelected()
        screen("21-cutefish-setup")
    }

    @Test fun cutefishUsesWaylandAndPreservesOtherDebianChoices() {
        val guest=Installed(File(ui.activity.filesDir,"linux-fish"),"Debian",Mode.PROOT,0,images[1].sha,
            initialEnvironment=DesktopEnvironment.CUTEFISH)
        ui.runOnIdle { ui.activity.setContent { androidx.compose.material3.MaterialTheme { SystemSheet(guest, {}, {}) } } }
        ui.onNodeWithText("Cutefish preview").performScrollTo().assertIsSelected()
        ui.onNodeWithText("Install Cutefish preview").performScrollTo().performClick()
        ui.onNodeWithText("Native Cutefish shell and dock").assertDoesNotExist()
        ui.onNodeWithText("download.cutefish.org",substring=true).performScrollTo().assertIsDisplayed()
        val reef="Include Reef for Mac apps"
        ui.onNodeWithText(reef).performScrollTo().assertIsOn()
        ui.onNodeWithText("Update Reef automatically").performScrollTo().assertIsOn()
        screen("35-reef-setup")
        ui.onNodeWithText(reef).performScrollTo().performClick().assertIsOff()
        ui.onNodeWithText("Update Reef automatically").assertDoesNotExist()
        val windows="Include Windows Apps"
        val autoWindows="Update Windows Apps automatically"
        ui.onNodeWithText(windows).performScrollTo().assertIsOn()
        ui.onNodeWithText(autoWindows).performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.onNodeWithText(reef).performScrollTo().performClick().assertIsOn()
        ui.onNodeWithText("Update Reef automatically").performScrollTo().assertIsOn()
        ui.onNodeWithText(windows).performScrollTo().performClick().assertIsOff()
        ui.onNodeWithText(autoWindows).assertDoesNotExist()
        ui.onNodeWithText("Allow at least 3 GiB",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText(windows).performScrollTo().performClick().assertIsOn()
        ui.onNodeWithText(autoWindows).performScrollTo().assertIsOff().performClick().assertIsOn()
        ui.onNodeWithText("Allow at least 6 GiB",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText(windows).performScrollTo()
        ui.onNodeWithText(autoWindows).performScrollTo()
        screen("43-windows-setup")
        ui.onNodeWithText("a searchable catalog of ARM64 Debian packages",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Wi-Fi and Bluetooth status appear in Cutefish Settings",substring=true).performScrollTo().assertIsDisplayed()
        screen("22-cutefish-nightly")
        ui.onNodeWithText("Cancel").performClick()
        ui.onNodeWithText("Start Cutefish preview").performScrollTo().performClick()
        ui.onNodeWithText("Wayland").assertIsSelected()
        ui.onNodeWithText("X11").assertDoesNotExist()
        val shell="Native Cutefish shell and dock"
        val frames="Direct Cutefish frames"
        val upgrade="update the ARM64 catalog and browser launcher"
        ui.waitUntil(5000) { ui.onAllNodesWithText(upgrade,substring=true).fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText(upgrade,substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText(frames).assertDoesNotExist()
        ui.onNodeWithText(shell).performScrollTo().assertIsOff().performClick().assertIsOn()
        ui.onNodeWithText("follows the desktop FPS limit",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText(frames).performScrollTo().assertIsOn()
        screen("24-cutefish-shell")
        ui.onNodeWithText(frames).performClick().assertIsOff()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOn()
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().performClick().assertIsOn()
        ui.onNodeWithText("Cutefish checks Vulkan and Zink",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Use Zink for Cutefish and OpenGL").performScrollTo().assertIsOn().performClick()
        ui.onNodeWithText("Cutefish uses software EGL",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Use Zink for Cutefish and OpenGL").performScrollTo().assertIsOff().performClick()
        ui.onNodeWithText("Cancel").performClick()
        ui.onNodeWithText("Start Cutefish preview").performScrollTo().performClick()
        ui.onNodeWithText(shell).assertIsOff()
        ui.onNodeWithText("Cancel").performClick()
        val store=File(guest.folder,"rootfs/opt/luminux-cutefish/current/usr/bin/luminux-store")
        check(store.parentFile!!.mkdirs() && store.createNewFile())
        check(!guest.hasCutefishStore())
        val catalog=File(guest.folder,"rootfs/opt/luminux-cutefish/current/store/debian.sqlite3")
        check(catalog.parentFile!!.mkdirs() && catalog.createNewFile())
        // A 0.7.98 bundle still needs a setup pass for the browser launcher.
        check(File(store.parentFile,"luminux-chromium").createNewFile())
        check(!guest.hasCutefishStore())
        ui.onNodeWithText("Start Cutefish preview").performScrollTo().performClick()
        ui.waitUntil(5000) { ui.onAllNodesWithText(upgrade,substring=true).fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText(upgrade,substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Cancel").performClick()
        check(File(store.parentFile,"luminux-browser").createNewFile())
        ui.runOnIdle {
            ui.activity.getSharedPreferences("desktops",android.content.Context.MODE_PRIVATE)
                .edit().putBoolean(nativeCutefishKey(guest.folder.name),true)
                .putBoolean(cutefishDirectKey(guest.folder.name),false).apply()
        }
        ui.onNodeWithText("Start Cutefish preview").performScrollTo().performClick()
        ui.onNodeWithText(shell).assertIsOn()
        ui.waitUntil(5000) {
            ui.onAllNodesWithText("Trust this Cutefish desktop").fetchSemanticsNodes().isNotEmpty()
        }
        ui.onNodeWithText("Apps, sign-ins and settings stay in Cutefish",substring=true)
            .performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Trust this Cutefish desktop").performScrollTo().assertIsOn()
        ui.onNodeWithText("Trust and start").assertExists()
        ui.onNodeWithText("Trust this Cutefish desktop").performClick().assertIsOff()
        ui.onNodeWithText("Continue").assertExists()
        ui.onNodeWithText(upgrade,substring=true).assertDoesNotExist()
        ui.onNodeWithText(frames).performScrollTo().assertIsOff()
        ui.onNodeWithText("Cancel").performClick()
        ui.onNodeWithText("KDE Plasma").performScrollTo().performClick()
        ui.onNodeWithText("Start KDE Plasma").performScrollTo().performClick()
        ui.onNodeWithText(shell).assertDoesNotExist()
        ui.onNodeWithText(frames).assertDoesNotExist()
        ui.onNodeWithText("X11").assertIsSelected()
        ui.onNodeWithText("Wayland").assertDoesNotExist()
    }

    @Test fun debianLxqtOffersTheGlibcWaylandClientAndPixman() {
        val guest=Installed(File(ui.activity.filesDir,"linux-777777"),"Debian",Mode.PROOT,0,images[1].sha)
        ui.runOnIdle { ui.activity.setContent { androidx.compose.material3.MaterialTheme { SystemSheet(guest, {}, {}) } } }
        ui.onNodeWithText("Start LXQt").performScrollTo().performClick()
        ui.onNodeWithText("X11").assertIsSelected()
        ui.onNodeWithText("Wayland").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOn()
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().performClick()
        ui.onNodeWithText("Pixman composes",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Try Vulkan compositor").assertDoesNotExist()
        screen("19-debian-wayland")
    }

    @Test fun ubuntuPlasmaSetupExplainsStorageAndScope() {
        val guest=Installed(File(ui.activity.filesDir,"linux-555555"),"Ubuntu",Mode.PROOT,0,images[2].sha)
        ui.runOnIdle { ui.activity.setContent { androidx.compose.material3.MaterialTheme { SystemSheet(guest, {}, {}) } } }
        ui.onNodeWithText("KDE Plasma").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Install KDE Plasma").performScrollTo().performClick()
        ui.onNodeWithText("4 GiB",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Plasma shell",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Continue").assertIsEnabled()
        screen("17-ubuntu-plasma")
    }

    @Test @Config(sdk=[35], qualifiers="w1280dp-h800dp-land-mdpi")
    fun dockedPlasmaRespectsRootlessLaunchAtLargeFontScale() {
        val guest=Installed(File(ui.activity.filesDir,"linux-666666"),"Ubuntu",Mode.PROOT,0,images[2].sha,SYSTEM)
        ui.runOnIdle { ui.activity.setContent {
            androidx.compose.runtime.CompositionLocalProvider(
                androidx.compose.ui.platform.LocalDensity provides androidx.compose.ui.unit.Density(1f,1.4f)
            ) {
                androidx.compose.material3.MaterialTheme(colorScheme=androidx.compose.material3.darkColorScheme()) {
                    SystemSheet(guest, {}, {})
                }
            }
        } }
        ui.onNodeWithText("KDE Plasma").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Start KDE Plasma").performScrollTo().performClick()
        ui.onNodeWithText("Native chroot").assertDoesNotExist()
        ui.onNodeWithText("Wayland").assertDoesNotExist()
        ui.onNodeWithText("X11").assertIsSelected()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOff()
        ui.onNodeWithText("Send changed regions",substring=true).performScrollTo().assertIsDisplayed()
        screen("21-x11-direct-large")
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().assertIsOff()
        ui.onNodeWithText("Continue").assertIsEnabled()
        screen("18-docked-plasma")
    }

    @Test fun importedDesktopRequiresAProfile() {
        val guest=Installed(File(ui.activity.filesDir,"linux-444444"),"Local",Mode.PROOT,0,"local")
        ui.runOnIdle { ui.activity.setContent { androidx.compose.material3.MaterialTheme { SystemSheet(guest, {}, {}) } } }
        ui.onNodeWithText("Install LXQt").assertDoesNotExist()
        ui.onNodeWithText("Ubuntu 24.04").performScrollTo().performClick()
        ui.onNodeWithText("Install LXQt").performScrollTo().performClick()
        ui.onNodeWithText("Only continue",substring=true).assertExists()
        ui.onNodeWithText("Continue").assertIsEnabled()
    }

    @Test fun rootlessDesktopOffersNoRootActions() {
        val alpine=Installed(File(ui.activity.filesDir,"linux-222222"),"Alpine Linux",Mode.PROOT,0,images.first().sha)
        ui.runOnIdle {
            ui.activity.setContent { androidx.compose.material3.MaterialTheme { SystemSheet(alpine, {}, {}) } }
        }
        ui.onNodeWithText("Start LXQt").performScrollTo().performClick()
        ui.onNodeWithText("Native chroot").assertDoesNotExist()
        ui.onNodeWithText("X11").performScrollTo().assertIsSelected()
        ui.onNodeWithText("Wayland").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Experimental · labwc",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.onNodeWithText("Direct presentation").performClick().assertIsOn()
        screen("13-wayland")
        ui.onNodeWithText("Try Vulkan compositor").assertDoesNotExist()
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().performClick()
        ui.onNodeWithText("Try Vulkan compositor").performScrollTo().assertIsOff().performClick().assertIsOn()
        ui.onNodeWithText("Experimental on Xclipse",substring=true).performScrollTo()
        screen("14-wayland-vulkan")
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().performClick()
        ui.onNodeWithText("Try Vulkan compositor").assertDoesNotExist()
        ui.onNodeWithText("X11").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithText("Direct presentation").performScrollTo().assertIsNotEnabled().assertIsOff()
        ui.onNodeWithText("Choose System Vulkan",substring=true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("720p").assertIsSelected()
        ui.onNodeWithText("Desktop audio").performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.onNodeWithText("Try GPU acceleration").performScrollTo().assertIsOff().performClick().assertIsOn()
        ui.onNodeWithText("Match landscape screen").assertDoesNotExist()
        ui.onNodeWithText("1280 × 720  ·  GPU requested").assertExists()
        ui.onNodeWithText("Use Zink for OpenGL").performScrollTo().assertIsOn().performClick().assertIsOff()
        ui.onNodeWithText("Use Zink for OpenGL").performClick().assertIsOn()
        ui.onNodeWithText("Shares one accessible",substring=true).performScrollTo()
        screen("11-rootless-desktop")
    }

    @Test fun previewFlow() {
        ui.onNodeWithText("Your first system").assertIsDisplayed()
        screen("01-desktops")
        ui.onNodeWithText("Add desktop").performClick()
        ui.onNodeWithText("Alpine Linux").assertIsDisplayed()
        screen("02-catalog")
        ui.onNodeWithText("Ubuntu").performClick()
        ui.onNodeWithText("PRoot").assertIsSelected()
        ui.onNodeWithText("Graphics driver").performScrollTo().performClick()
        ui.onNode(hasText("Android default") and isSelected()).assertExists()
        ui.onNodeWithText("Import ZIP").performClick()
        ui.onNodeWithText("Trust this driver?").assertExists()
        ui.onNodeWithText("Cancel").performClick()
        ui.onNodeWithText("System Vulkan").performScrollTo().performClick()
        ui.onNodeWithText("chroot").performScrollTo().performClick().assertIsSelected()
        ui.onNodeWithContentDescription("12 gigabytes").performScrollTo().performClick()
        ui.onNodeWithText("Persistent cache · 12 GB").assertExists()
        ui.onNodeWithText("Install with chroot").performScrollTo().performClick()
        ui.onNodeWithText("Install Ubuntu?").assertIsDisplayed()
        ui.onNodeWithText("Cache · 12 GB",substring=true).assertExists()
        ui.onNodeWithText("Cancel").performClick()
        screen("03-setup")
        ui.onNodeWithContentDescription("Back").performClick()
        ui.onNodeWithText("Settings").performClick()
        ui.onNodeWithText("Dark").performClick()
        ui.waitUntil(5000) { ui.onAllNodesWithText("16").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText("16").performScrollTo().performClick()
        ui.waitUntil(5000) { ui.onAllNodesWithText("16 GB").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText("16 GB").assertExists()
        screen("04-settings-dark")
        ui.onNodeWithText("Desktops").performClick()
        screen("05-desktops-dark")
    }

    @Test @Config(sdk = [35], qualifiers = "w1280dp-h800dp-land-mdpi")
    fun docked() {
        ui.onNodeWithText("Add desktop").assertIsDisplayed()
        screen("06-docked")
        ui.onNodeWithText("Add desktop").performClick()
        ui.onNodeWithText("Debian").performClick()
        ui.onNodeWithText("chroot").performClick()
        ui.onNodeWithText("chroot").assertIsSelected()
        screen("07-docked-setup")
    }
}
