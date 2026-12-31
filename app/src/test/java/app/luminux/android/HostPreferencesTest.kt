// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.Activity
import android.app.AppOpsManager
import android.os.Process
import android.provider.Settings.System as SystemSettings
import android.view.WindowManager.LayoutParams
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
@LooperMode(LooperMode.Mode.PAUSED)
class HostPreferencesTest {
    @Test fun overridesAreWindowOnlyBoundedAndRestored()=runBlocking {
        val activity=Robolectric.buildActivity(Activity::class.java).setup().get()
        val window=activity.window
        val keep=LayoutParams.FLAG_KEEP_SCREEN_ON
        val resolver=activity.contentResolver
        SystemSettings.putInt(resolver,SystemSettings.SCREEN_BRIGHTNESS,91)
        window.attributes=window.attributes.apply { screenBrightness=.6f }
        window.clearFlags(keep)
        repeat(11) { HostPreferences.apply(activity,"dimmer") }
        assertEquals(.05f,window.attributes.screenBrightness,.0001f)
        HostPreferences.apply(activity,"brightness-reset")
        assertEquals(.6f,window.attributes.screenBrightness,.0001f)
        repeat(11) { HostPreferences.apply(activity,"brighter") }
        assertEquals(1f,window.attributes.screenBrightness,.0001f)
        HostPreferences.apply(activity,"awake-on")
        assertTrue(window.attributes.flags and keep!=0)
        window.addFlags(LayoutParams.FLAG_SECURE)
        HostPreferences.restore(activity)
        HostPreferences.restore(activity)
        assertEquals(.6f,window.attributes.screenBrightness,.0001f)
        assertEquals(0,window.attributes.flags and keep)
        assertTrue(window.attributes.flags and LayoutParams.FLAG_SECURE!=0)
        assertEquals(91,SystemSettings.getInt(resolver,SystemSettings.SCREEN_BRIGHTNESS))
    }

    @Test fun onlyFixedValuesAndCurrentSpecialAccessAllowWrites()=runBlocking {
        val activity=Robolectric.buildActivity(Activity::class.java).setup().get()
        val ops=shadowOf(checkNotNull(activity.getSystemService(AppOpsManager::class.java)))
        fun access(mode:Int)=ops.setMode(AppOpsManager.OPSTR_WRITE_SETTINGS,Process.myUid(),activity.opPackageName,mode)
        val resolver=activity.contentResolver
        val key=SystemSettings.SCREEN_OFF_TIMEOUT
        SystemSettings.putInt(resolver,key,15_000)
        access(AppOpsManager.MODE_IGNORED)
        assertEquals("write-access",HostPreferences.apply(activity,"timeout-30"))
        assertEquals(15_000,SystemSettings.getInt(resolver,key))
        access(AppOpsManager.MODE_ALLOWED)
        HostPreferences.apply(activity,"timeout-120")
        assertEquals(120_000,SystemSettings.getInt(resolver,key))
        for(bad in listOf("timeout-0","timeout-999","timeout-120\n","screen_off_timeout=2","clock-13"))
            assertEquals("Unknown control",HostPreferences.apply(activity,bad))
        access(AppOpsManager.MODE_IGNORED)
        assertEquals("write-access",HostPreferences.apply(activity,"timeout-600"))
        assertEquals(120_000,SystemSettings.getInt(resolver,key))
    }

    @Test fun snapshotHasOnlyShortPublicLabels()=runBlocking {
        val activity=Robolectric.buildActivity(Activity::class.java).setup().get()
        SystemSettings.putInt(activity.contentResolver,SystemSettings.SCREEN_OFF_TIMEOUT,30_000)
        val snapshot=HostPreferences.status(activity)
        assertEquals("30 sec",snapshot["timeout"])
        assertEquals(setOf("display","brightness","awake","volume","output","battery","thermal","saver","input",
            "clock","timeout","adaptive","rotation","haptics","touchsound"),snapshot.keys)
        assertTrue(snapshot.values.all { it.length in 1..60 && it.all { c -> c in ' '..'~' && c!='=' } })
    }
}
