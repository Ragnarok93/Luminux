// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.Activity
import android.os.Looper
import android.view.InputDevice
import android.view.KeyEvent
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class PhysicalKeyboardTest {
    private val keyboard=InputDevice.SOURCE_KEYBOARD
    private val alpha=InputDevice.KEYBOARD_TYPE_ALPHABETIC

    @Test fun aShortcutOrMediaRemoteCannotSuppressTheKeyboard() {
        fun reports(vararg codes:Int)=typingKeyboard(false,true,keyboard,alpha) { requested ->
            BooleanArray(requested.size) { requested[it] in codes }
        }
        assertFalse(reports(KeyEvent.KEYCODE_Q,KeyEvent.KEYCODE_ENTER))
        assertFalse(reports(KeyEvent.KEYCODE_SPACE,KeyEvent.KEYCODE_DEL))
        assertFalse(reports(KeyEvent.KEYCODE_Q,KeyEvent.KEYCODE_A))
        assertTrue(reports(KeyEvent.KEYCODE_A,KeyEvent.KEYCODE_Q,KeyEvent.KEYCODE_SPACE))
        assertTrue(typingKeyboard(false,true,keyboard or InputDevice.SOURCE_MOUSE,alpha) { keys ->
            BooleanArray(keys.size) { true }
        })
    }

    @Test fun unknownKeyMapsKeepAndroidsPhysicalKeyboardClassification() {
        assertTrue(typingKeyboard(false,true,keyboard,alpha) { throw SecurityException() })
        assertTrue(typingKeyboard(false,true,keyboard,alpha) { BooleanArray(it.size) })
        assertTrue(typingKeyboard(false,true,keyboard,alpha) { booleanArrayOf() })
        assertFalse(typingKeyboard(true,true,keyboard,alpha) { error("virtual device queried") })
        assertFalse(typingKeyboard(false,false,keyboard,alpha) { error("disabled device queried") })
    }

    @Test fun keyboardAttachedBetweenTapAndDispatchSuppressesImeUntilNextRequest() {
        Robolectric.buildActivity(Activity::class.java).setup().use { controller ->
            val activity=controller.get()
            val editor=EditText(activity)
            activity.setContentView(editor)
            controller.windowFocusChanged(true)
            val ime=shadowOf(activity.getSystemService(InputMethodManager::class.java))
            val main=shadowOf(Looper.getMainLooper())
            var attached=false
            editor.showSessionKeyboard { attached }
            attached=true
            main.idle()
            assertFalse(ime.isSoftInputVisible)
            attached=false
            editor.showSessionKeyboard { attached }
            main.idle()
            assertTrue(ime.isSoftInputVisible)
        }
    }
}
