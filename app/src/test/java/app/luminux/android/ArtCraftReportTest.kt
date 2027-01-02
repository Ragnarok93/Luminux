// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.*
import org.junit.Test

class ArtCraftReportTest {
    @Test fun previewFailureIsIndependentOfTheWindowBackend() {
        assertEquals("Last FilmCraft CPU preview fallback · Texture size limit",filmcraftFallback("size\n"))
        for(value in listOf("software","format","panic","memory","validation","device","init"))
            assertNotNull(filmcraftFallback("$value\n"))
        for(value in listOf("size","software /home/private\n","format\nextra\n","unknown\n"))
            assertNull(filmcraftFallback(value))
    }

    @Test fun openedWindowDoesNotConfirmAcceleration() {
        val names=listOf("PhotoCraft","VectorCraft","FilmCraft","LightCraft","EffectCraft",
            "DesignCraft","PdfCraft","AniCraft","TextureCraft","MaterialCraft")
        for(name in names) {
            assertEquals("$name · Window opened · Xclipse Vulkan requested",
                artcraftSummary("${name.lowercase()} xclipse mapped 0 none\n"))
        }
        assertEquals("FilmCraft · Starting · Adreno Vulkan requested",
            artcraftSummary("filmcraft adreno starting 0 none\n"))
        assertEquals("LightCraft · Exited · Custom renderer requested",
            artcraftSummary("lightcraft manual exited 0 none\n"))
    }

    @Test fun retryPreservesFirstFailureUntilItFailsItself() {
        for((route,label) in listOf("retry" to "Software", "gpu-retry" to "GPU")) {
            assertEquals("PhotoCraft · Starting · $label retry requested · First attempt signal 11",
                artcraftSummary("photocraft $route starting -11 signal\n"))
            assertEquals("PhotoCraft · Window opened · $label retry requested · First attempt exit 1 · Graphics error",
                artcraftSummary("photocraft $route mapped 1 graphics\n"))
            assertEquals("PhotoCraft · Launch failed · $label retry requested · exit 127 · Library error",
                artcraftSummary("photocraft $route failed 127 library\n"))
        }
        assertEquals("TextureCraft · Launch failed · Software rendering requested · signal 9 · Memory error",
            artcraftSummary("texturecraft software failed -9 memory\n"))
        for(reason in listOf("wayland","panic","other")) {
            assertNotNull(artcraftSummary("pdfcraft software failed 255 $reason\n"))
        }
        assertNotNull(artcraftSummary("materialcraft xclipse failed -64 signal\n"))
    }

    @Test fun rejectUnexpectedGuestTextAndMalformedExitCodes() {
        val good="photocraft xclipse mapped 0 none"
        for(bad in listOf(good,"$good\n\n","$good\n/home/user/private\n","$good secret\n",
            "/home/user/project xclipse failed 1 other\n","photocraft user-driver failed 1 other\n",
            "photocraft xclipse other 0 none\n","photocraft xclipse failed 1 /home/user\n",
            "photocraft  xclipse mapped 0 none\n","photocraft xclipse mapped 1 none\n",
            "photocraft gpu-retry mapped 1 /home/user\n","photocraft gpu-retry-x mapped 1 graphics\n",
            "photocraft software starting 0 graphics\n","a".repeat(512)+"\n")) {
            assertNull(artcraftSummary(bad))
        }
        for(code in listOf("-65","256","+1","01","-0","1.0","2147483648","")) {
            assertNull(artcraftSummary("filmcraft xclipse failed $code other\n"))
        }
    }
}
