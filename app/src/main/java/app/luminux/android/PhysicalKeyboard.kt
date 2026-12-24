package app.luminux.android

import android.content.Context
import android.hardware.input.InputManager
import android.os.Build
import android.view.InputDevice
import android.view.View
import android.view.Window
import android.view.WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM
import android.view.inputmethod.InputMethodManager
import androidx.compose.runtime.*
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat

internal val LocalPhysicalKeyboard=compositionLocalOf { false }

// Android also reports keyboard sources for remotes, buttons and controllers.
// Use the typing capability, independent of USB, Bluetooth or a wireless dongle.
internal fun typingKeyboard(virtual:Boolean,enabled:Boolean,sources:Int,keyboardType:Int)=
    !virtual && enabled && (sources and InputDevice.SOURCE_KEYBOARD)==InputDevice.SOURCE_KEYBOARD &&
        keyboardType==InputDevice.KEYBOARD_TYPE_ALPHABETIC

private fun Context.hasTypingKeyboard():Boolean {
    val input=getSystemService(InputManager::class.java)
    return input.inputDeviceIds.any { id ->
        val device=input.getInputDevice(id) ?: return@any false
        typingKeyboard(device.isVirtual,Build.VERSION.SDK_INT<27 || device.isEnabled,
            device.sources,device.keyboardType)
    }
}

internal class KeyboardMonitor(private val window:Window,
    private val scan:()->Boolean={ window.context.hasTypingKeyboard() }
):InputManager.InputDeviceListener {
    private val input=window.context.getSystemService(InputManager::class.java)
    var connected by mutableStateOf(false)
        private set

    fun start() {
        input.registerInputDeviceListener(this,null)
        refresh()
    }
    fun stop()=input.unregisterInputDeviceListener(this)
    override fun onInputDeviceAdded(deviceId:Int)=refresh()
    override fun onInputDeviceRemoved(deviceId:Int)=refresh()
    override fun onInputDeviceChanged(deviceId:Int)=refresh()

    private fun refresh() {
        // Recheck all devices so unplugging one of two keyboards keeps the IME hidden.
        val present=scan()
        if(present==connected) return
        connected=present
        if(present) {
            WindowCompat.getInsetsController(window,window.decorView).hide(WindowInsetsCompat.Type.ime())
            // Prevent Android from opening the IME on focus, even when the
            // system preference allows a virtual keyboard alongside hardware.
            window.addFlags(FLAG_ALT_FOCUSABLE_IM)
        } else {
            window.clearFlags(FLAG_ALT_FOCUSABLE_IM)
            window.decorView.post {
                if(!connected) window.currentFocus?.let { view ->
                    view.context.getSystemService(InputMethodManager::class.java).restartInput(view)
                }
            }
        }
    }
}

// Recheck at dispatch time in case a keyboard arrived during the cursor delay.
internal fun View.showSessionKeyboard() {
    if(!isAttachedToWindow || !requestFocus()) return
    post {
        if(isAttachedToWindow && hasWindowFocus() && isFocused && !context.hasTypingKeyboard())
            context.getSystemService(InputMethodManager::class.java).showSoftInput(this,0)
    }
}
