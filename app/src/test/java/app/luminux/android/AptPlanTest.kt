package app.luminux.android

import java.io.File
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class AptPlanTest {
    @Test fun refreshUsesThePackagedGuestHelperInBothModes() {
        val context=RuntimeEnvironment.getApplication()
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
                    assertFalse(script.contains("Check-Valid-Until=false"))
                } finally {
                    removeTree(stage)
                }
            }
        }
    }
}
