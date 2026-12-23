package app.luminux.android

import java.io.File
import java.io.IOException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class AlpineMirrorTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun onlyStockLocalPathsCanRequestDownloads() {
        val path="community/aarch64/libc++-1.2-r0.apk"
        val json="""[{"repositories":["system/installed","/tmp/main"]},{"download-url":"/tmp/$path"},{"download-url":"/tmp/$path"}]"""
        assertEquals(setOf(path),AlpineMirror.packages(json))
        for (bad in listOf("/tmp/main/aarch64/../a.apk","https://other/a.apk",
                "/tmp/main/x86_64/a.apk","/tmp/main/aarch64/a.apk?other","/tmp/main/aarch64/a%2Fb.apk")) {
            assertThrows(IOException::class.java) { AlpineMirror.packages("""[{"download-url":"$bad"}]""") }
        }
    }

    @Test fun stoppingBeforeRequestLeavesNoReadyMarkers() {
        val mirror=AlpineMirror(temp.root)
        mirror.stop()
        mirror.run()
        assertFalse(File(temp.root,"index.ready").exists())
        assertFalse(File(temp.root,"packages.ready").exists())
    }
}
