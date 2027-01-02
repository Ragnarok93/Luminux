package app.luminux.android

import android.media.AudioDeviceInfo
import java.io.*
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class SessionsTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun onlyTheCutefishDesktopCanRequestTheFixedAndroidMount() {
        val helper=GuestRuntime(File("/lib"),temp.root)
        val display=java.util.UUID.randomUUID()
        val home=java.util.UUID.randomUUID()
        val requested=helper.chroot(temp.root,"desktop-browser",display,RenderNode.FIRST,home,androidFiles=true)
        assertTrue(requested.last().endsWith(" $display 128 android-files home-$home"))
        assertFalse(requested.last().contains("/storage/"))
        assertFalse(helper.chroot(temp.root,"desktop-browser",display).last().contains("android-files"))
        for(action in listOf("apt","desktop","kvm","kvm-system","shell","probe","check","home")) {
            assertThrows(IllegalArgumentException::class.java) {
                helper.chroot(temp.root,action,display,androidFiles=true)
            }
        }
        assertEquals(listOf("-b","/storage/emulated/10:/mnt/Android!"),
            androidFilesBind(File("/storage/emulated/10"),1010001))
        assertThrows(IllegalArgumentException::class.java) {
            androidFilesBind(File("/storage/emulated/0"),1010001)
        }
    }

    @Test fun androidMountNeverCoversUserFilesOrFollowsGuestAliases() {
        val root=temp.newFolder("guest")
        val other=temp.newFolder("unrelated")
        val mnt=File(root,"mnt")
        val target=File(mnt,"Android")
        Files.createSymbolicLink(mnt.toPath(),other.toPath())
        assertFalse(androidMountPoint(root))
        assertFalse(File(other,"Android").exists())
        Files.delete(mnt.toPath())
        assertTrue(mnt.mkdir())
        Files.createSymbolicLink(target.toPath(),other.toPath())
        assertFalse(androidMountPoint(root))
        Files.delete(target.toPath())
        assertTrue(androidMountPoint(root))
        assertTrue(androidMountPoint(root))
        val note=File(target,"keep")
        note.writeText("user content")
        assertFalse(androidMountPoint(root))
        assertEquals("user content",note.readText())
    }

    @Test fun onlyCleanCutefishLogoutSkipsTheTerminal() {
        assertTrue(isCutefishLogout(Task.DESKTOP,DesktopEnvironment.CUTEFISH,0))
        for(status in listOf(1,125,137,-9))
            assertFalse(isCutefishLogout(Task.DESKTOP,DesktopEnvironment.CUTEFISH,status))
        for(task in Task.entries.filter { it!=Task.DESKTOP })
            assertFalse(isCutefishLogout(task,DesktopEnvironment.CUTEFISH,0))
        for(environment in DesktopEnvironment.entries.filter { it!=DesktopEnvironment.CUTEFISH })
            assertFalse(isCutefishLogout(Task.DESKTOP,environment,0))
    }

    @Test fun onlyNativeGpuStartupFailuresExplainTheFailedGraphicsCheck() {
        for(mode in listOf(Mode.PROOT,Mode.CHROOT)) {
            val command=Command(emptyList(),emptyList(),mode=mode,environment=DesktopEnvironment.CUTEFISH,
                nativeCutefish=true,gpu=true,zink=true)
            for((code,stage) in mapOf(91 to "hardware Vulkan",92 to "compositor",93 to "hardware OpenGL")) {
                val message=checkNotNull(command.cutefishGpuFailure(code))
                assertTrue(stage in message)
                assertTrue("tap Done" in message)
                assertFalse(isCutefishLogout(Task.DESKTOP,command.environment,code))
                assertNull(command.copy(gpu=false).cutefishGpuFailure(code))
                assertNull(command.copy(zink=false).cutefishGpuFailure(code))
                assertNull(command.copy(nativeCutefish=false).cutefishGpuFailure(code))
                assertNull(command.copy(environment=DesktopEnvironment.LXQT).cutefishGpuFailure(code))
            }
            for(other in listOf(null,0,1,90,94,125,137,-9)) assertNull(command.cutefishGpuFailure(other))
        }
    }

    @Test fun nativeDriversAndDesktopPackagesMatchTheGuestAbi() {
        assertEquals(6,DesktopProfile.DEBIAN.freeGiB(DesktopEnvironment.CUTEFISH))
        assertEquals(3,DesktopProfile.DEBIAN.freeGiB(DesktopEnvironment.CUTEFISH,includeWindows=false))
        assertEquals("guest/luminux-wl",DesktopProfile.ALPINE.waylandClient)
        assertEquals("guest/glibc/luminux-wl",DesktopProfile.DEBIAN.waylandClient)
        assertNull(DesktopProfile.UBUNTU.waylandClient)
        assertTrue(DesktopProfile.DEBIAN.waylandAvailable(DesktopEnvironment.LXQT))
        assertFalse(DesktopProfile.DEBIAN.waylandAvailable(DesktopEnvironment.XFCE))
        for(driver in listOf("adreno","xclipse")) {
            assertEquals("guest/$driver.so",DesktopProfile.ALPINE.driverAsset(driver))
            for(profile in listOf(DesktopProfile.DEBIAN,DesktopProfile.UBUNTU)) {
                assertEquals("guest/glibc/$driver.so",profile.driverAsset(driver))
                assertEquals(profile==DesktopProfile.DEBIAN,DesktopEnvironment.CUTEFISH in profile.environments)
                assertEquals(profile==DesktopProfile.DEBIAN,profile.waylandAvailable(DesktopEnvironment.CUTEFISH))
                assertTrue(DesktopEnvironment.entries.filter { it!=DesktopEnvironment.CUTEFISH }.all { it in profile.environments })
                assertEquals(4,profile.freeGiB(DesktopEnvironment.PLASMA))
                assertEquals(2,profile.freeGiB(DesktopEnvironment.XFCE))
                assertFalse(profile.waylandAvailable(DesktopEnvironment.PLASMA))
                assertTrue(profile.scriptHeader(DesktopEnvironment.PLASMA).endsWith("environment=plasma\n"))
            }
        }
        assertThrows(IllegalArgumentException::class.java) { DesktopProfile.DEBIAN.driverAsset("../adreno") }
        assertEquals("plasmashell",DesktopEnvironment.PLASMA.panel)
        assertEquals("Start KDE Plasma",Task.DESKTOP.label(DesktopEnvironment.PLASMA))
        assertEquals("Install KDE Plasma",Task.SETUP.label(DesktopEnvironment.PLASMA))
    }

    @Test fun browserLaunchReportsAreStrictAndNeverConfirmAccelerationOrIsolation() {
        val good="chromium normal vulkan private\n"
        val report=checkNotNull(BrowserReport.parse(good))
        assertEquals("Chromium",report.name)
        assertTrue(report.detail.contains("Sandbox requested"))
        assertTrue(report.detail.contains("chrome://sandbox"))
        assertTrue(report.detail.contains("ANGLE Vulkan requested for WebGL"))
        assertTrue(report.detail.contains("GPU compositing"))
        assertTrue(report.detail.contains("chrome://gpu"))
        assertFalse(report.detail.contains("verified",ignoreCase=true))
        val retry=checkNotNull(BrowserReport.parse("brave temporary retry shared\n"))
        assertEquals("Brave",retry.name)
        assertTrue(retry.detail.contains("Sandbox off"))
        assertTrue(retry.detail.contains("Shared Android process IDs"))
        assertTrue(retry.detail.contains("Software rendering retry"))
        val blocked=checkNotNull(BrowserReport.parse("vivaldi blocked software proot\n"))
        assertEquals("Vivaldi",blocked.name)
        assertTrue(blocked.detail.contains("PRoot"))
        assertTrue(blocked.detail.contains("sandbox unavailable"))
        assertFalse(blocked.detail.contains("rendering requested"))
        val rejected=checkNotNull(BrowserReport.parse("chromium normal restricted private\n"))
        assertTrue(rejected.detail.contains("GPU sandbox startup failed"))
        assertNull(BrowserReport.parse("brave android software proot\n"))
        assertTrue(checkNotNull(BrowserReport.parse("brave failed software proot\n")).detail.contains("Launch failed"))
        for(bad in listOf("",good.dropLast(1),good+good,good.replace("\n","\r\n"),
            good.replace("chromium","browser"),good.replace("normal","verified"),good.replace("vulkan","gpu"),
            good.replace("private","/private/session"),good.replace(" ","  "),good.replace(" ","\u0000"),
            "a".repeat(512)+"\n")) assertNull(BrowserReport.parse(bad))
    }

    @Test fun nativeWaylandDoesNotImplyGpuComposition() {
        val gpu="zink\nMesa Zink\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\n"
        val software=gpu+"pixman\nwayland\nshm\n"
        assertTrue(vulkanReport(software,true).hardware)
        assertTrue(vulkanReport(software,true).detail.contains("Wayland presentation"))
        assertEquals(WaylandReport("Native Wayland","Pixman · CPU","Shared memory"),waylandReport(software,true))
        assertEquals("Xwayland",waylandReport(gpu+"fallback\nxcb\nunknown",true)?.api)
        assertNull(waylandReport(gpu.replace("labwc","/tmp/Xvnc"),true))
        assertFalse(vulkanReport(gpu,true).hardware)
    }

    @Test fun vulkanCompositionNeedsCompleteMatchingEvidence() {
        val good="driver\nllvmpipe\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\nvulkan\nwayland\ndmabuf"
        assertEquals(WaylandReport("Native Wayland","Vulkan · GPU","DMA-BUF",true),waylandReport(good,true))
        for(invalid in listOf(good.replace("dmabuf","shm"),good.replace("wayland","xcb"),
            good.replace("IntegratedGpu","Cpu"),good.replace("RADV Xclipse","llvmpipe"),
            good.replace("dmabuf","private text"),good.replace("xclipse","adreno"))) {
            assertEquals("Unverified",waylandReport(invalid,true)?.compositor)
        }
        assertEquals("Unverified",waylandReport(good,false)?.compositor)
    }

    @Test fun cutefishClientsDistinguishVulkanFromWindowedGL() {
        for((gpu,label) in mapOf("xclipse" to "Xclipse","adreno" to "Adreno")) {
            assertEquals("$label Vulkan frames unverified · Zink frames passed",cutefishClientSummary("$gpu zink\n"))
            assertEquals("$label Vulkan frames passed · Zink frames passed after synchronized GPU retry",
                cutefishClientSummary("$gpu zink-sync\n","hardware\n"))
            val unverified=cutefishClientSummary("$gpu zink-unverified\n")
            assertTrue("App frames unverified" in unverified)
            assertFalse("Zink frames passed" in unverified)
            assertFalse("Software" in unverified)
            assertTrue("cache disabled" in cutefishClientSummary("$gpu zink-cold-unverified\n"))
            assertTrue("App frames unverified" in cutefishClientSummary("xclipse zink-wsi-unverified\n"))
            assertEquals("Unverified",cutefishClientSummary("adreno zink-wsi-unverified\n"))
            assertTrue(cutefishClientSummary("$gpu zink-off\n").endsWith("Zink disabled"))
            for(old in listOf("gl-blank","gl-failed")) assertEquals("Unverified",cutefishClientSummary("$gpu $old\n"))
        }
        for(route in listOf("zink-wsi","zink-linear")) {
            assertTrue("Zink frames passed" in cutefishClientSummary("xclipse $route\n"))
            assertEquals("Unverified",cutefishClientSummary("adreno $route\n"))
        }
        for(reason in listOf("vk-failed","disabled","missing")) {
            assertTrue(cutefishClientSummary("software $reason\n").startsWith("Software · "))
        }
        for(raw in listOf("","software zink\n","xclipse zink","llvmpipe zink\n","adreno zink\nprivate\n",
            "software zink-sync\n","adreno zink-sync\nprivate\n","xclipse zink-sync")) {
            assertEquals("Unverified",cutefishClientSummary(raw))
        }
    }

    @Test fun cutefishRequiresItsOwnZinkEvidenceAndVerifiedHardware() {
        for(reason in listOf("verified","synchronized")) {
            val sample="zink\n$reason\nzink Vulkan 1.4 (RADV Xclipse)\n120\n"
            val report=cutefishReport(sample,true,true)
            assertTrue(report.hardware)
            assertEquals(120,report.startupHz)
            assertEquals(reason=="synchronized","Synchronized retry" in report.detail)
            assertFalse(cutefishReport(sample,false,true).hardware)
            assertFalse(cutefishReport(sample,true,false).hardware)
            for(bad in listOf(sample.dropLast(1),sample+"path\n",sample.replace("120","501"),
                sample.replace("120","0"),sample.replace(reason,"failed"),sample.replace("zink Vulkan","Vulkan"),
                sample.replace("Xclipse","llvmpipe"),sample.replace("Xclipse","SwiftShader"),
                sample.replace("Xclipse","x".repeat(151)),sample.replace("Xclipse","X\u0000"))) {
                assertEquals("Renderer unverified",cutefishReport(bad,true,true).detail)
            }
        }
        for(reason in listOf("disabled","zink-off","unverified")) {
            val fallback=cutefishReport("software\n$reason\n\n90\n",true,true)
            assertTrue(fallback.detail.startsWith("Software EGL"))
            assertEquals(90,fallback.startupHz)
            assertFalse(fallback.hardware)
        }
        for(reason in listOf("failed","timeout","synchronized","verified"))
            assertEquals("Renderer unverified",cutefishReport("software\n$reason\n\n90\n",true,true).detail)
    }

    @Test fun cutefishReadbackCountersAreBoundedAndSeparateFromDisplayUpdates() {
        val sample="120\n500000\n300000\n518400000000\n1036800000000\n"
        val stats=checkNotNull(cutefishStats(sample))
        assertTrue(stats.summary().contains("50.0% of full frames · 300000/500000 partial"))
        for(bad in listOf("","60\n0\n0\n0\n0\n",sample+"42\n",sample.dropLast(1),
            sample.replace("120","-1"),sample.replace("120","501"),sample.replace("300000","500001"),
            sample.replace("300000","-1"),sample.replace("500000","18446744073709551615"),
            sample.replace("1036800000000","1"),sample.replace("518400000000","9999999999999"))) {
            assertNull(cutefishStats(bad))
        }
    }

    @Test fun cutefishTimesUseOnlyDirectSamplesAndValidateAllFields() {
        val base="120\n56\n40\n50000000\n51609600\n"
        val data=checkNotNull(cutefishStats(base+"4\n4920\n5800\n2\n"))
        assertTrue(data.summary().contains("1.23 ms draw · 1.45 ms readback · 4 timed · 2 deferred"))
        for(extra in listOf("","0\n0\n0\n0\n")) {
            assertFalse(checkNotNull(cutefishStats(base+extra)).summary().contains("ms draw"))
        }
        for(extra in listOf("4\n","0\n1\n1\n0\n","57\n2\n1\n0\n","1\n2\n1\n-1\n",
            "1\n3\n4\n0\n0\n","1\n9223372036854775808\n4\n0\n","1\n3\n4\n\n")) {
            assertNull(cutefishStats(base+extra))
        }
    }

    @Test fun cutefishPboDistinguishesQueuedFramesFromCompletedSamples() {
        val common="120\n56\n40\n50000000\n51609600\n"
        val measured=common+"4\n4920\n5800\n2\n"
        val pbo=checkNotNull(cutefishStats(measured+"1\n5\n3000\n9000\n3\n"))
        assertEquals(CutefishReadback.PBO,pbo.mode)
        val detail=pbo.summary()
        assertTrue(detail.contains("GLES PBO"))
        assertTrue(detail.contains("1.23 ms draw · 1.45 ms map and convert · 4 timed · 2 deferred"))
        assertTrue(detail.contains("5 queued · 0.60 ms enqueue · 2.25 ms to fence detection (includes polling) · 3 coalesced"))
        assertFalse(detail.contains("ms readback"))
        val pending=checkNotNull(cutefishStats(common+"0\n0\n0\n0\n1\n1\n1230\n0\n0\n")).summary()
        assertTrue(pending.contains("1 queued · 1.23 ms enqueue"))
        assertFalse(pending.contains("fence detection"))
        assertFalse(pending.contains("ms draw"))
        val sync=checkNotNull(cutefishStats(measured+"0\n0\n0\n0\n0\n")).summary()
        assertTrue(sync.contains("Synchronous"))
        assertTrue(sync.contains("1.45 ms readback"))
        assertFalse(sync.contains("PBO"))
        val fallback=checkNotNull(cutefishStats(measured+"2\n2\n900\n2300\n1\n")).summary()
        assertTrue(fallback.contains("Synchronous fallback"))
        assertTrue(fallback.contains("1.23 ms draw"))
        assertTrue(fallback.contains("2 queued · 0.45 ms enqueue · 1 coalesced"))
        assertFalse(fallback.contains("fence detection") || fallback.contains("ms readback") ||
            fallback.contains("map and convert"))
        assertFalse(checkNotNull(cutefishStats(measured)).summary().contains("Synchronous"))
    }

    @Test fun cutefishRejectsMalformedAndInconsistentAsyncCounters() {
        val measured="120\n56\n40\n50000000\n51609600\n4\n4920\n5800\n2\n"
        for(extra in listOf("1\n5\n3000\n9000\n", "1\n5\n3000\n9000\n3", "1\n5\n3\n9\n3\n4\n",
            "3\n0\n0\n0\n0\n","4294967297\n5\n0\n0\n0\n","0\n5\n0\n0\n0\n",
            "1\n3\n0\n0\n0\n","2\n0\n0\n100\n0\n","1\n5\n-1\n0\n0\n",
            "1\n5\n0\n18446744073709551615\n0\n","1\n5\n0\n0\nnone\n")) {
            assertNull(cutefishStats(measured+extra))
        }
    }

    @Test fun directFramesPreserveTheChosenPresenterAndRequireAndroid13() {
        assertTrue(useHardwareFrames(33,true,CANVAS,true))
        assertTrue(useHardwareFrames(37,true,CANVAS,true))
        assertFalse(useHardwareFrames(32,true,CANVAS,true))
        assertFalse(useHardwareFrames(37,false,CANVAS,true))
        assertTrue(useHardwareFrames(33,false,SYSTEM,true))
        assertTrue(useHardwareFrames(37,false,"custom",true))
        assertFalse(useHardwareFrames(32,false,SYSTEM,true))
        assertFalse(useHardwareFrames(37,false,"custom",false))
        assertFalse(useHardwareFrames(37,true,CANVAS,false))
        assertTrue(useHardwareFrames(37,true,SYSTEM,true))
        assertTrue(useHardwareFrames(37,true,"custom",true))
        assertFalse(useHardwareFrames(37,true,"custom",false))
    }

    @Test fun bufferReuseNeedsBothOutputsAndTheLastFrameReference() {
        var available=0
        var closed=0
        val slot=FrameLease<AutoCloseable> { available++ }
        assertTrue(slot.acquire().isEmpty())
        slot.retain()
        slot.retain()
        slot.release(AutoCloseable { closed++ })
        slot.release()
        assertEquals(0,available)
        assertThrows(IllegalStateException::class.java) { slot.acquire() }
        slot.release(AutoCloseable { closed++ })
        assertEquals(1,available)
        val fences=slot.acquire()
        assertEquals(2,fences.size)
        fences.forEach { it.close() }
        slot.retain()
        slot.release(AutoCloseable { closed++ })
        slot.retire()
        slot.release(AutoCloseable { closed++ })
        assertEquals(4,closed)
        assertEquals(1,available)
        assertThrows(IllegalStateException::class.java) { slot.acquire() }
    }

    @Test fun changePacketsDefaultToFullOnDiscontinuities() {
        for(r in Resolution.values()) {
            val size=r.standard
            val total=size.width*size.height
            val reader=FrameDamage.Reader(size)
            val mask=java.nio.ByteBuffer.wrap(reader.packet).order(java.nio.ByteOrder.LITTLE_ENDIAN)
            fun update(bits:Long,tag:Int=64):Int {
                mask.putLong(reader.packet.size-8,bits)
                reader.accept(tag)
                return reader.damage.area
            }
            assertEquals(total,update(1L))
            assertEquals(32*(size.height%32),update(1L shl (size.width/32-1)))
            assertEquals(total,update(0L))
            assertEquals(total,update(-1L))
            assertEquals(total,update(1L shl (size.width/32)))
            assertEquals(total,update(1L,66))
            assertEquals(total,update(1L,67))
            assertEquals(total,update(1L,67))
            assertThrows(IllegalArgumentException::class.java) { update(1L,68) }
        }
    }

    @Test fun missedChangesAccumulateUntilEachSlotIsWritten() {
        val size=Resolution.FULL_HD.standard
        val slots=List(3) { FrameDamage(size) }
        val change=FrameDamage(size)
        fun reuse(index:Int,bits:Long):Int {
            change.clear()
            change.rows[0]=bits
            for(slot in slots) slot.merge(change)
            val count=slots[index].area
            slots[index].clear()
            return count
        }
        for(i in slots.indices) assertEquals(1920*1080,reuse(i,1L shl i))
        assertEquals(2*1024,reuse(1,8))
        assertEquals(4*1024,reuse(0,18))
        assertEquals(3*1024,reuse(2,8))
    }

    @Test fun pixelCopyReportsOnlyTheRollingWindow() {
        val stats=TransferStats(1000)
        stats.record(55,1000)
        repeat(120) { stats.record(44,if(it%2==0) 50 else 1000) }
        assertTrue(stats.summary()!!.endsWith("52.5% of full frames · 60/120 partial"))
    }

    @Test fun intervalStatsExcludeIdleAndResetOnModeChange() {
        val stats=UpdateCadence()
        for(t in listOf(1L,9L,26L,1030L,1038L)) stats.record(t*1000000,120)
        assertTrue(stats.summary()!!.contains("17.00 ms p95 · 1/3"))
        stats.record(1046000000L,60)
        assertNull(stats.summary())
        val output=PresentationStats()
        output.submit(15)
        output.submit(18)
        output.reconnect()
        output.submit(30)
        output.ack(2000000,1000000,"Vulkan")
        assertTrue(output.describe("Main")!!.endsWith("1.00 ms p95 · 1 completed · 2 skipped"))
    }

    @Test fun transferTimeUsesTheLatest120Samples() {
        val stats=TransferStats()
        assertNull(stats.summary())
        stats.record(999999999)
        for(i in 1L..120L) stats.record(i*1000000)
        assertEquals("Android transfer · 60.50 ms avg · 114.00 ms p95 · 120 frames",stats.summary())
    }

    @Test fun directMotionSamplingUsesTheMappedBytesWithoutMovingTheReadPosition() {
        val motion=DesktopMotion()
        val pixels=java.nio.IntBuffer.allocate(64*64)
        pixels.position(20)
        repeat(4) { n ->
            for(i in 0 until pixels.capacity()) pixels.put(i,n*32)
            motion.observe(pixels,64)
        }
        assertTrue(motion.moving)
        assertEquals(20,pixels.position())
    }

    @Test fun cubeRetryReportsOnlyMatchingExitCodesAndBackends() {
        val name="test-vulkan-31"
        for(suffix in listOf("wayland-139","xcb-ok","xcb-999","xcb-private"))
            File(temp.root,"$name.$suffix").createNewFile()
        File(temp.root,"test-vulkan-3.wayland-ok").createNewFile()
        Files.createSymbolicLink(File(temp.root,"$name.wayland-ok").toPath(),File(temp.root,"$name.xcb-ok").toPath())
        val result=CubeAttempts.take(temp.root,name)
        assertEquals("Native Wayland exited early (code 139) → Xwayland finished",result.describe(true))
        assertEquals("",CubeAttempts.take(temp.root,name).describe(true))
        assertTrue(File(temp.root,"test-vulkan-3.wayland-ok").exists())
        assertEquals("X11 finished",CubeAttempts(null,"finished").describe(false))
    }

    @Test fun compositorFailureStageIsIndependentOfSuccessfulGuestProbe() {
        val raw="zink\nMesa Zink\nlabwc\nxclipse\nRADV Xclipse, type: IntegratedGpu\nshared\ngears\nfallback-capture\nwayland\nshm"
        assertTrue(vulkanReport(raw,true).hardware)
        assertEquals("Pixman · DMA-BUF capture check failed",waylandReport(raw,true)?.compositor)
        assertEquals("Unverified",waylandReport(raw.replace("capture","other"),true)?.compositor)
    }

    @Test fun testRequestsWaitForTheirOwnLinuxResponse() {
        kotlinx.coroutines.runBlocking {
            val requests=MediaRequests(temp.root)
            File(temp.root,"test-audio-0.done").createNewFile()
            assertEquals(MediaResult.NO_REPLY,requests.submit(MediaAction.SOUND,250) { error("stale result") })
            assertFalse(File(temp.root,"test-audio-1.request").exists())
            val active=File(temp.root,"test-audio-2.running")
            val guest=kotlin.concurrent.thread {
                val request=File(temp.root,"test-audio-2.request")
                for(i in 1..100) {
                    if(request.renameTo(active)) break
                    Thread.sleep(10)
                }
            }
            var started=false
            assertEquals(MediaResult.COMPLETE,requests.submit(MediaAction.SOUND,3000) {
                started=true
                assertTrue(active.renameTo(File(temp.root,"test-audio-2.done")))
            })
            guest.join()
            assertTrue(started)
            assertFalse(File(temp.root,"test-audio-2.done").exists())
        }
    }

    @Test fun waylandBufferChecksSizeOrientationAndChannelsBeforePresentation() {
        val data=java.nio.IntBuffer.wrap(intArrayOf(0x123456,0x059409,0x022204,0x0199aa))
        val pixels=IntArray(4)
        readSharedFrame(64,data,pixels,2)
        assertEquals(0xff123456.toInt(),pixels.first())
        readSharedFrame(65,data,pixels,2)
        assertEquals(0xff022204.toInt(),pixels.first())
        readSharedFrame(66,data,pixels,2)
        assertEquals(0xff563412.toInt(),pixels.first())
        readSharedFrame(67,data,pixels,2)
        assertEquals(0xff042202.toInt(),pixels.first())
        assertThrows(IllegalArgumentException::class.java) { readSharedFrame(68,data,pixels,2) }
        assertThrows(IllegalArgumentException::class.java) { readSharedFrame(64,data,IntArray(8),2) }
    }

    @Test fun desktopMotionIgnoresSmallChangesAndRepeatedFrames() {
        val motion=DesktopMotion()
        val pixels=IntArray(1280*720)
        motion.observe(pixels,1280)
        repeat(12) {
            pixels[0]=it*0x10101
            motion.observe(pixels,1280)
        }
        assertEquals(0,motion.updates)
        fun change(value:Int) {
            for(y in 0 until 80) pixels.fill(value,y*1280,y*1280+80)
            motion.observe(pixels,1280)
        }
        repeat(6) { change(0xff0000) }
        assertEquals(1,motion.updates)
        assertFalse(motion.moving)
        change(0x00ff00)
        change(0x0000ff)
        assertTrue(motion.moving)
        assertFalse(DesktopMotion().moving)
    }

    @Test fun playbackRequiresProgressThroughAnAudibleBlock() {
        val test=PlaybackCheck()
        test.observe(5000) { error("No audio submitted") }
        assertTrue(test.result(null,false,5).contains("no sound"))
        test.received=true
        assertTrue(test.result(null,false,5).contains("did not start"))
        test.written(5480)
        test.written(5960)
        test.observe(5479) { error("Still queued") }
        assertTrue(test.result(null,false,5).contains("did not advance"))
        test.observe(5480) { "Speaker" }
        assertEquals("Speaker",test.playedOn)
        assertTrue(test.result(null,false,5).contains("Speaker"))
        assertTrue(test.result(null,false,0).contains("zero"))
        assertTrue(test.result(null,true,5).contains("muted"))
        assertEquals("Linux error",test.result("Linux error",false,5))
    }

    @Test fun playbackHandlesTrackReplacementAndFrameCounterWrap() {
        val test=PlaybackCheck()
        test.written(480)
        test.released()
        test.observe(1000) { error("Stale write") }
        test.written(0x100000020L)
        test.observe(-1) { error("Before wrap") }
        test.observe(32) { "USB audio" }
        assertEquals("USB audio",test.playedOn)
    }

    @Test fun usbPreferenceRequiresActualRouteAndPlaybackProgress() {
        val route=PlaybackRoute()
        val usb=AudioDeviceInfo.TYPE_USB_HEADSET
        val hdmi=AudioDeviceInfo.TYPE_HDMI
        assertFalse(route.observe(7,true,null,null,0).contains("advancing"))
        assertTrue(route.observe(7,true,4,hdmi,1000).contains("different output"))
        assertTrue(route.observe(7,true,4,hdmi,1480).contains("advancing · HDMI"))
        assertFalse(route.observe(7,true,7,usb,1960).contains("advancing"))
        assertFalse(route.observe(7,true,7,usb,1960).contains("advancing"))
        assertEquals("Playback advancing · USB audio",route.observe(7,true,7,usb,2440))
        assertTrue(route.observe(7,false,4,hdmi,2920).contains("declined"))
        assertEquals("Playback advancing · HDMI",route.observe(null,true,4,hdmi,3400))
        val fresh=PlaybackRoute()
        assertFalse(fresh.observe(null,true,7,usb,-30).contains("advancing"))
        assertTrue(fresh.observe(null,true,7,usb,50).contains("advancing"))
        assertEquals("USB audio",outputLabel(AudioDeviceInfo.TYPE_USB_DEVICE))
        assertEquals("USB audio",outputLabel(AudioDeviceInfo.TYPE_USB_ACCESSORY))
        assertEquals("HDMI",outputLabel(AudioDeviceInfo.TYPE_HDMI_EARC))
    }

    @Test fun audioTestContainsStereoPcmAt48kHz() {
        val data=java.nio.ByteBuffer.wrap(stereoChime()).order(java.nio.ByteOrder.LITTLE_ENDIAN)
        assertEquals(96044,data.capacity())
        assertEquals(2,data.getShort(22).toInt())
        assertEquals(48000,data.getInt(24))
        assertEquals(16,data.getShort(34).toInt())
        assertEquals(96000,data.getInt(40))
        data.position(44)
        var nonzero=0
        while(data.hasRemaining()) {
            val left=data.short
            assertEquals(left,data.short)
            if(left.toInt()!=0) nonzero++
        }
        assertTrue(nonzero>23000)
    }

    @Test fun zinkNeedsBothAnAcceleratedGlProbeAndHardwareVulkan() {
        val gl="zink\nzink Vulkan 1.4 (RADV)\nXvnc\n"
        val gpu="xclipse\nAMD Radeon, type: IntegratedGpu"
        assertTrue(graphicsReport(gl+gpu,true).hardware)
        assertTrue(graphicsReport(gl+"adreno\nTurnip, type: IntegratedGpu",true).hardware)
        assertFalse(graphicsReport(gl+gpu,false).hardware)
        assertFalse(graphicsReport(gl+"software-disabled\nllvmpipe, type: Cpu",true).hardware)
        assertFalse(graphicsReport(gl.replace("RADV","llvmpipe")+gpu,true).hardware)
        assertFalse(graphicsReport("zink\nMesa\nXvnc\n"+gpu,true).hardware)
        val fallback="zink-failed\nllvmpipe\nXvnc\n"+gpu
        assertEquals("CPU rendering",graphicsReport(fallback,true).verdict)
        assertTrue(vulkanReport(fallback,true).hardware)
        val unused=graphicsReport("zink-failed\n\nlabwc\n"+gpu,true)
        assertEquals("Unverified",unused.verdict)
        assertFalse(unused.detail.contains("Software"))
    }

    @Test fun autoRefreshTracksResolutionAndSimultaneousOutputs() {
        val mode=OutputMode(1080,2340,60f)
        val main=outputRates(mode,listOf(mode.copy(hz=90f),mode.copy(hz=119.88f),
            mode.copy(width=720,hz=144f),mode.copy(hz=Float.NaN)),60f)
        assertEquals(119.88f,main.request(0),.001f)
        assertEquals(90f,main.request(90),.001f)
        assertEquals(120,streamTarget(main,null,0))
        val dock=outputRates(OutputMode(1920,1080,144f),emptyList(),144f)
        assertEquals(144,streamTarget(main,dock,0))
        assertEquals(90,streamTarget(main,dock,90))
        assertEquals(120,streamTarget(main,dock,120))
        assertEquals(144,streamTarget(null,dock,0))
        assertEquals(120,streamTarget(main,null,0))
        assertEquals(60,streamTarget(null,null,0))
        val tv=outputRates(mode,emptyList(),60f)
        assertEquals(60,streamTarget(tv,null,120))
        assertEquals(60f,tv.request(90),0f)
        assertEquals(120,streamTarget(main,tv,0))
    }

    @Test fun deadlinesIncludeWorkAndRecoverFromStallsAndRateChanges() {
        for(hz in listOf(60,90,120,144,240)) {
            val clock=RequestClock()
            var now=0L
            assertEquals(0L,clock.waitMillis(now,hz))
            repeat(hz) {
                now+=2_000_000L
                now+=clock.waitMillis(now,hz)*1_000_000L
            }
            assertTrue("drift at $hz Hz: $now",now in 999_000_000L..1_000_000_000L)
            assertEquals(0L,clock.waitMillis(3_000_000_000L,hz))
            assertTrue(clock.waitMillis(3_001_000_000L,hz)>0)
            assertEquals(0L,clock.waitMillis(3_002_000_000L,75))
        }
    }

    @Test fun liveRateChangeChecksTheGuestResponse() {
        kotlinx.coroutines.runBlocking {
            val requests=MediaRequests(temp.root)
            val ack=File(temp.root,"test-refresh-120-1.done")
            val guest=kotlin.concurrent.thread {
                val request=File(temp.root,"test-refresh-120-1.request")
                for(i in 1..100) {
                    if(request.renameTo(ack)) break
                    Thread.sleep(10)
                }
            }
            assertEquals(MediaResult.COMPLETE,requests.refresh(120))
            guest.join()
            assertFalse(ack.exists())
            assertTrue(runCatching { requests.refresh(0) }.exceptionOrNull() is IllegalArgumentException)
        }
    }

    @Test fun desktopRateCountsIntervalsAndResetsOnIdle() {
        val meter=DesktopRate()
        assertEquals("Waiting for frames",meter.label(0))
        repeat(100) { meter.record(it*40_000_000L) }
        assertEquals("25.0 FPS · 40.0 ms",meter.label(4_000_000_000))
        assertEquals("0 FPS · Idle",meter.label(5_000_000_000))
        meter.record(5_200_000_000)
        assertEquals("Sparse updates",meter.label(5_200_000_000))
        meter.record(5_250_000_000)
        assertEquals("20.0 FPS · 50.0 ms",meter.label(5_250_000_000))
    }

    @Test fun accelerationRequiresMeasurement() {
        assertFalse(graphicsReport("accelerated\nllvmpipe (LLVM)",true).hardware)
        assertFalse(graphicsReport("accelerated\n",true).hardware)
        assertFalse(graphicsReport("accelerated\nAdreno",false).hardware)
        assertFalse(graphicsReport("no-node\nllvmpipe",true).hardware)
        assertTrue(graphicsReport("no-node\nllvmpipe",true).detail.contains("DRM"))
        assertTrue(graphicsReport("accelerated\nMesa Adreno",true).hardware)
    }

    @Test fun gpuIsExplicitAndLimitedToAccessibleRenderNodes() {
        assertNull(chooseNode(false) { error("must never probe without opt-in") })
        assertNull(chooseNode(true) { false })
        assertEquals(RenderNode.SECOND,chooseNode(true) { it.path=="/dev/dri/renderD129" })
        val runtime=GuestRuntime(File("/lib"),temp.root)
        assertTrue(runtime.chroot(temp.root,"desktop",java.util.UUID.randomUUID(),RenderNode.FIRST).last().endsWith(" 128"))
        assertThrows(IllegalArgumentException::class.java){runtime.chroot(temp.root,"shell",node=RenderNode.FIRST)}
    }

    @Test fun selectLinuxVulkanByAccessibleDevice() {
        assertNull(guestDevice(false,Family.ADRENO){error("no probe")})
        assertNull(guestDevice(true,Family.XCLIPSE){it==RenderNode.KGSL})
        assertEquals(RenderNode.KGSL,guestDevice(true,Family.ADRENO){true})
        assertEquals(RenderNode.FIRST,guestDevice(true,Family.XCLIPSE){true})
        assertEquals("none",guestIcd(null,Family.ADRENO))
        assertEquals("adreno",guestIcd(RenderNode.KGSL,Family.ADRENO))
        assertEquals("xclipse",guestIcd(RenderNode.SECOND,Family.XCLIPSE))
        assertEquals("none",guestIcd(RenderNode.FIRST,null))
        val args=GuestRuntime(File("/lib"),temp.root).chroot(temp.root,"desktop",java.util.UUID.randomUUID(),RenderNode.KGSL)
        assertTrue(args.last().endsWith(" kgsl"))
    }

    @Test fun guestVulkanRequiresItsOwnPresentationResult() {
        val base="no-node\nllvmpipe\nXvnc\n"
        val radv=base+"xclipse\nAMD Radeon Graphics (RADV MAGELLAN), type: IntegratedGpu"
        assertTrue(vulkanReport(radv,true).hardware)
        assertEquals("GPU verified",vulkanReport(radv,true).verdict)
        assertEquals("CPU rendering",graphicsReport(radv,true).verdict)
        assertEquals("Unverified",vulkanReport("",true).verdict)
        assertEquals("CPU rendering",vulkanReport(base+"software-driver\nllvmpipe, type: Cpu",true).verdict)
        assertFalse(graphicsReport(radv,true).hardware)
        assertFalse(vulkanReport(radv,false).hardware)
        assertTrue(vulkanReport(base+"adreno\nTurnip Adreno 650, type: IntegratedGpu",true).hardware)
        assertFalse(vulkanReport(base+"adreno\nllvmpipe, type: IntegratedGpu",true).hardware)
        assertFalse(vulkanReport(base+"xclipse\nUnknown, type: Cpu",true).hardware)
        assertFalse(vulkanReport(base+"software-driver\nllvmpipe (LLVM), type: Cpu",true).hardware)
        assertEquals("Unavailable",vulkanReport("",true).renderer)
    }

    @Test fun processScopeComesFromTheRunningSession() {
        val report="disabled\nllvmpipe\nXvnc\nsoftware-disabled\nllvmpipe, type: Cpu\n"
        assertNull(runtimeReport(report))
        assertNull(runtimeReport(report+"unrecognized"))
        assertEquals("Native chroot · Shared Android process IDs",runtimeReport(report+"shared\n"))
        assertEquals("Native chroot · Private process IDs",runtimeReport(report+"private\n"))
        assertEquals("PRoot · No root required",runtimeReport(report+"proot\n"))
    }

    @Test fun desktopRuntimeIsExplicit() {
        val rootless=Installed(temp.root,"Alpine",Mode.PROOT,0,images.first().sha)
        val rooted=rootless.copy(mode=Mode.CHROOT)
        assertEquals(Mode.PROOT,runtimeFor(rootless,Task.DESKTOP,null))
        assertThrows(IllegalArgumentException::class.java){runtimeFor(rootless,Task.DESKTOP,Mode.CHROOT)}
        assertEquals(Mode.CHROOT,runtimeFor(rooted,Task.DESKTOP,null))
        assertEquals(Mode.PROOT,runtimeFor(rooted,Task.DESKTOP,Mode.PROOT))
        assertEquals(Mode.CHROOT,runtimeFor(rooted,Task.SHELL,Mode.PROOT))
        for(task in listOf(Task.REFRESH,Task.INSTALL,Task.SETUP))
            assertEquals(Mode.PROOT,runtimeFor(rooted,task,Mode.CHROOT))
    }

    @Test fun desktopCommandOnlyAcceptsGeneratedToken() {
        val helper=GuestRuntime(File("/lib"),temp.root)
        val token=java.util.UUID.randomUUID()
        assertTrue(helper.chroot(temp.root,"desktop",token).last().endsWith(" $token"))
        assertTrue(helper.chroot(temp.root,"desktop-browser",token,RenderNode.FIRST).last().endsWith(" $token 128"))
        assertThrows(IllegalArgumentException::class.java){helper.chroot(temp.root,"desktop-browser")}
        assertThrows(IllegalArgumentException::class.java){helper.chroot(temp.root,"desktop-browser extra",token)}
        assertThrows(IllegalArgumentException::class.java){helper.chroot(temp.root,"desktop")}
        assertThrows(IllegalArgumentException::class.java){helper.chroot(temp.root,"shell",token)}
        assertThrows(IllegalArgumentException::class.java){helper.chroot(File("/tmp/name x"),"desktop",token)}
    }

    @Test fun temporaryAccountUsesAppUidWithoutChangingOtherAccounts() {
        val original="root:x:0:0:root:/root:/bin/sh\nluminux:x:1000:1000::/home/luminux:/bin/sh\n"
        val mapped=mappedAccount(original,11001)
        assertTrue(mapped.startsWith("root:x:0:0:root:/root:/bin/sh\n"))
        assertTrue(mapped.contains("luminux:x:11001:11001:"))
        assertFalse(mapped.contains("luminux:x:1000:"))
        assertThrows(IllegalArgumentException::class.java){mappedAccount(original,0)}
        assertThrows(IllegalArgumentException::class.java){mappedAccount(original+"alt:x:11001:11001::/:/bin/sh",11001)}
    }

    @Test fun releaseDesktopLockOnStop() {
        val lease=holdSession(temp.root)
        assertTrue(lease.channel.isOpen)
        lease.close()
        assertFalse(lease.channel.isOpen)
        holdSession(temp.root).close()
    }

    @Test fun landscapeDoesNotCropAndTouchUsesTheSameBounds() {
        for (preset in Resolution.entries) {
            val size=preset.standard
            assertEquals(size.height*16,size.width*9)
            val area=desktopViewport(1536,709,size)
            assertEquals(Viewport(138,0,1260,709),area)
            assertEquals(0,area.guestX(138f,size))
            assertEquals(0,area.guestY(0f,size))
            assertEquals(size.width/2,area.guestX(768f,size))
            assertEquals(size.height/2,area.guestY(354.5f,size))
            assertEquals(size.width-1,area.guestX(1397.99f,size))
            assertEquals(size.height-1,area.guestY(708.99f,size))
            val portrait=desktopViewport(709,1536,size)
            assertEquals(709,portrait.width)
            assertTrue(portrait.top>0)
            assertEquals(0,portrait.guestY(portrait.top.toFloat(),size))
            assertEquals(Viewport(210,0,1920,1080),desktopViewport(2340,1080,size))
            assertEquals(Viewport(0,0,1920,1080),desktopViewport(1920,1080,size))
        }
        assertThrows(IllegalArgumentException::class.java) { DesktopSize(2340,1080) }
        assertThrows(IllegalArgumentException::class.java) { DesktopSize(1560,720) }
        assertThrows(IllegalArgumentException::class.java) { DesktopSize(1280,0) }
    }

    @Test fun firstDisplayRequestAlwaysAsksForTheEntireChosenGeometry() {
        Resolution.entries.map { it.standard }.forEach { size ->
            val saved=ByteArrayOutputStream()
            val reader=FrameReader(DataInputStream(ByteArrayInputStream(byteArrayOf())),DataOutputStream(saved),size)
            reader.request(true)
            val packet=DataInputStream(ByteArrayInputStream(saved.toByteArray()))
            assertEquals(3,packet.readUnsignedByte())
            assertEquals(0,packet.readUnsignedByte())
            assertEquals(0,packet.readInt())
            assertEquals(size.width,packet.readUnsignedShort())
            assertEquals(size.height,packet.readUnsignedShort())
        }
    }

    @Test fun packageNamesOnly() {
        assertEquals("apk add nano git",packages(true,"nano  git"))
        assertEquals("install_apt g++",packages(false,"g++"))
        for(bad in listOf("","--test","-test","git;","a/b","name|name","a*")) {
            assertThrows(IllegalArgumentException::class.java){ packages(false,bad) }
        }
    }

    @Test fun respectGuestDnsAndRejectLinkedHome() {
        val root=temp.root
        val etc=temp.newFolder("etc")
        val conf=File(etc,"resolv.conf")
        updateResolver(root,listOf("192.0.2.1"))
        assertTrue(conf.readText().contains("192.0.2.1"))
        updateResolver(root,listOf("192.0.2.2"))
        assertTrue(conf.readText().contains("192.0.2.2"))
        conf.writeText("nameserver 192.0.2.3")
        updateResolver(root,listOf("192.0.2.4"))
        assertEquals("nameserver 192.0.2.3",conf.readText())
        Files.createSymbolicLink(File(root,"home").toPath(),etc.toPath())
        assertThrows(IllegalStateException::class.java) { prepareHome(root) }
    }

    @Test fun noShellTextInChrootInvocation() {
        val backend=GuestRuntime(File("/lib"),temp.root)
        assertTrue(backend.chroot(temp.root,"shell").last().contains(" shell "))
        assertThrows(IllegalArgumentException::class.java){ backend.chroot(temp.root,"other") }
    }

    @Test fun cursorUpdatesDistinguishQTerminalFromDesktopAndKeepFrameIntact() {
        // Hotspots and scanline spans captured by tools/read-frame.py on Alpine.
        val payload=ByteArrayOutputStream()
        DataOutputStream(payload).use { out ->
            fun cursor(width:Int,x:Int,y:Int,spans:List<IntRange>) {
                out.writeShort(0);out.writeShort(1)
                out.writeShort(x);out.writeShort(y);out.writeShort(width);out.writeShort(spans.size)
                out.writeInt(-239)
                out.write(ByteArray(width*spans.size*4))
                spans.forEach { range -> out.writeShort(range.sumOf { 0x8000 ushr it }) }
            }
            cursor(10,1,1,(1..9).map { 0..it } + listOf(0..9,0..6,0..7,0..7,5..8,5..8,6..7))
            cursor(9,4,8,List(3){0..8}+listOf(2..6)+List(8){3..5}+listOf(2..6)+List(3){0..8})
            cursor(0,0,0,emptyList())
        }
        val requests=ByteArrayOutputStream()
        val reader=FrameReader(DataInputStream(payload.toByteArray().inputStream()),DataOutputStream(requests))
        val pixels=intArrayOf(123)
        reader.receive(pixels)
        assertFalse(reader.pixelUpdate)
        reader.request(true)
        assertEquals(0,requests.toByteArray()[1].toInt())
        assertEquals(0,reader.right)
        assertFalse(reader.cursor!!.text)
        reader.receive(pixels)
        assertTrue(reader.cursor!!.text)
        assertEquals(0xff000000.toInt(),reader.cursor!!.pixels[8])
        assertEquals(0,reader.cursor!!.pixels[9*5])
        reader.receive(pixels)
        assertNull(reader.cursor)
        assertEquals(123,pixels.single())
    }

    @Test fun onlyPhysicalTypingKeyboardsSuppressTouchInput() {
        val keyboard=android.view.InputDevice.SOURCE_KEYBOARD
        val alpha=android.view.InputDevice.KEYBOARD_TYPE_ALPHABETIC
        val mouse=android.view.InputDevice.SOURCE_MOUSE
        assertTrue(typingKeyboard(false,true,keyboard,alpha))
        assertTrue(typingKeyboard(false,true,keyboard or mouse,alpha))
        assertFalse(typingKeyboard(true,true,keyboard,alpha))
        assertFalse(typingKeyboard(false,false,keyboard,alpha))
        assertFalse(typingKeyboard(false,true,mouse,alpha))
        assertFalse(typingKeyboard(false,true,keyboard,android.view.InputDevice.KEYBOARD_TYPE_NON_ALPHABETIC))
    }

    @Test fun softKeyboardProducesPairedRfbPressAndRelease() {
        val data=DataInputStream(ByteArrayInputStream(keyStrokes(intArrayOf(65,0xff0d,desktopSymbol(0x1f642)))))
        for(symbol in listOf(65,0xff0d,0x0101f642)) {
            assertEquals(0x04010000,data.readInt())
            assertEquals(symbol,data.readInt())
            assertEquals(0x04000000,data.readInt())
            assertEquals(symbol,data.readInt())
        }
        assertEquals(0,data.available())
    }

    @Test fun framebufferHandlesShortReadsAndRejectsInvalidRectangles() {
        val payload=ByteArrayOutputStream()
        DataOutputStream(payload).use { out ->
            out.writeBytes("RFB 003.008\n")
            out.write(byteArrayOf(1,1))
            out.writeInt(0)
            out.writeShort(1280); out.writeShort(720)
            out.write(ByteArray(16)); out.writeInt(0)
            for(x in listOf(10,1280)) {
                out.writeShort(0);out.writeShort(1)
                out.writeShort(x);out.writeShort(1);out.writeShort(1);out.writeShort(1)
                out.writeInt(0)
                out.write(byteArrayOf(1,2,3,0))
            }
        }
        val input=object:ByteArrayInputStream(payload.toByteArray()) {
            override fun read(b:ByteArray,off:Int,len:Int)=super.read(b,off,minOf(2,len))
        }
        val response=ByteArrayOutputStream()
        val reader=FrameReader(DataInputStream(input),DataOutputStream(response))
        reader.handshake()
        reader.request(false)
        val pixels=IntArray(1280*720)
        assertTrue(reader.receive(pixels))
        assertEquals(0xff030201.toInt(),pixels[1290])
        val next=response.size()
        reader.request(true)
        assertEquals(1,response.toByteArray()[next+1].toInt())
        assertEquals(listOf(10,1,11,2),listOf(reader.left,reader.top,reader.right,reader.bottom))
        assertThrows(IllegalArgumentException::class.java){reader.receive(pixels)}
    }
}
