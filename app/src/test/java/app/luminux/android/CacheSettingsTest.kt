// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.unit.Density
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w320dp-h640dp-xhdpi")
class CacheSettingsTest {
    @get:Rule val ui = createAndroidComposeRule<MainActivity>()

    @Test fun compactLargeTextConfirmsEvictionAndClearing() {
        val usage = mutableStateOf(CacheSnapshot(8, 3_000_000_000L, 5, 100_000_000L, 2L, 500_000_000L))
        var clears = 0
        var resized = 0
        ui.runOnIdle {
            ui.activity.setContent {
                MaterialTheme(colorScheme = darkColorScheme()) {
                    CompositionLocalProvider(LocalDensity provides Density(LocalDensity.current.density, 1.6f)) {
                        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                            CacheControls(usage.value, false, { resized = it }, {
                                clears++
                                usage.value = usage.value.copy(entries = 0, usedBytes = 0L, hits = 0L, reusedBytes = 0L)
                            })
                        }
                    }
                }
            }
        }
        ui.onNodeWithText("Available storage", substring = true).assertExists()
        ui.onNodeWithText("5 files cached", substring = true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("2 cache hits", substring = true).performScrollTo().assertIsDisplayed()
        ui.onNodeWithText("2").performScrollTo().performClick()
        ui.onNodeWithText("Cancel").performClick()
        ui.runOnIdle { assertEquals(0, resized) }
        ui.onNodeWithText("2").performScrollTo().performClick()
        ui.onNodeWithText("Reduce").performClick()
        ui.runOnIdle { assertEquals(2, resized) }
        ui.onNodeWithText("Clear cache").performScrollTo().performClick()
        ui.onNodeWithText("Cancel").performClick()
        ui.runOnIdle { assertEquals(0, clears) }
        ui.onNodeWithText("2 cache hits", substring = true).assertExists()
        ui.onNodeWithText("Clear cache").performScrollTo().performClick()
        ui.onNodeWithText("Clear").performClick()
        ui.onNodeWithText("Clear cache").assertIsNotEnabled()
        ui.onNodeWithText("0 cache hits", substring = true).assertExists()
        ui.runOnIdle { assertEquals(1, clears) }
    }

    @Test fun instanceSettingsChangeOnlyTheOpenInstallation() {
        val dir = ui.activity.filesDir.resolve("linux-choice").apply { mkdirs() }
        val item = Installed(dir,"Alpine",Mode.PROOT,0L,images.first().sha,initialCacheGB=4)
        ui.runOnIdle {
            ui.activity.setContent {
                MaterialTheme { InstanceStorage(item) }
            }
        }
        ui.onNodeWithText("Storage settings").performClick()
        ui.onNodeWithText("Home").assertExists()
        ui.onNodeWithText("Android files").assertDoesNotExist()
        ui.waitUntil(5000) { ui.onAllNodesWithText("4 GB").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithContentDescription("12 gigabytes").performScrollTo().performClick()
        ui.waitUntil(5000) { ui.onAllNodesWithText("12 GB").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText("Done").performClick()
        assertEquals(12,StorageCache(ui.activity,item).snapshot().limitGB)
        assertEquals(DEFAULT_CACHE_GB,defaultCacheLimit(ui.activity))
    }

    @Test fun androidFilesAreOptInPerInstallationAndCanBeDisabledAfterRevocation() {
        val item=Installed(ui.activity.filesDir.resolve("linux-files"),"Cutefish",Mode.PROOT,0L,cutefishBase.sha)
        val other=item.copy(folder=ui.activity.filesDir.resolve("linux-other"))
        val prefs=storagePreferences(ui.activity,item)
        val saved=storagePreferences(ui.activity,other)
        saved.edit().putBoolean(ANDROID_FILES,true).apply()
        val current=mutableStateOf(item)
        ui.runOnIdle {
            ui.activity.setContent {
                MaterialTheme {
                    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                        AndroidFilesSettings(current.value,enabled=true)
                    }
                }
            }
        }
        ui.onNodeWithText("Share with this desktop").assertIsOff().assertIsNotEnabled()
        ui.onNodeWithText("Open All files access").performScrollTo().assertIsEnabled()
        assertEquals(false,prefs.contains(ANDROID_FILES))
        ui.runOnIdle { current.value=other }
        ui.onNodeWithText("Sharing paused",substring=true).assertExists()
        ui.onNodeWithText("Share with this desktop").performScrollTo().assertIsOn().performClick()
        ui.onNodeWithText("Share with this desktop").assertIsOff()
        assertEquals(false,saved.getBoolean(ANDROID_FILES,true))
        assertEquals(false,prefs.contains(ANDROID_FILES))
    }

    @Test fun activityCanBeResetEvenAfterAndroidEvictsTheFiles() {
        var cleared = false
        ui.runOnIdle {
            ui.activity.setContent {
                MaterialTheme {
                    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                        CacheControls(CacheSnapshot(8, 0L, 0, 10_000_000_000L, 1L, 123L),
                            false, {}, { cleared = true })
                    }
                }
            }
        }
        ui.onNodeWithText("0 files cached", substring = true).assertExists()
        ui.onNodeWithText("1 cache hit · ", substring = true).assertExists()
        ui.onNodeWithText("Clear cache").performScrollTo().assertIsEnabled().performClick()
        ui.onNodeWithText("This resets cache activity.", substring = true).assertExists()
        ui.onNodeWithText("Clear").performClick()
        ui.runOnIdle { assertEquals(true, cleared) }
    }

    @Test @Config(sdk = [35], qualifiers = "w1280dp-h800dp-land-mdpi")
    fun expandedSettingsPersistsLimitAndRefreshesOnReturn() {
        fun waitForLimit(size: Int) {
            ui.waitUntil(5000) { ui.onAllNodesWithText("$size GB").fetchSemanticsNodes().isNotEmpty() }
        }
        ui.onNodeWithText("Settings").performClick()
        waitForLimit(8)
        for (gb in listOf(2, 4, 6, 8, 10, 12, 16)) {
            ui.onNodeWithContentDescription("$gb gigabytes").assertIsEnabled()
        }
        ui.waitUntil(5000) { ui.onAllNodesWithText("Clear cache").fetchSemanticsNodes().isNotEmpty() }
        ui.onNodeWithText("Clear cache").assertIsNotEnabled()
        ui.onNodeWithText("12").performScrollTo().performClick()
        waitForLimit(12)
        assertEquals("Default visible to setup before leaving",12,defaultCacheLimit(ui.activity))
        assertEquals("Legacy downloads keep their own limit",8,StorageCache(ui.activity).snapshot().limitGB)
        ui.onNodeWithText("Desktops").performClick()
        assertEquals("Limit after switching tabs",12,defaultCacheLimit(ui.activity))
        setDefaultCacheLimit(ui.activity,4)
        ui.onNodeWithText("Settings").performClick()
        waitForLimit(4)
    }
}
