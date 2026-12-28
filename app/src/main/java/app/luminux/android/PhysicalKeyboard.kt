package app.luminux.android

import android.content.Context
import android.hardware.input.InputManager
import android.os.Build
import android.view.InputDevice
import android.view.KeyEvent
import android.view.View
import android.view.Window
import android.view.WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM
import android.view.inputmethod.InputMethodManager
import androidx.compose.runtime.*
import androidx.core.view.SoftwareKeyboardControllerCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat

internal val LocalPhysicalKeyboard=compositionLocalOf { false }

// A single KEYCODE_Q mapping can make a remote look alphabetic. Query each
// device separately, since a phone's buttons and a mouse can both expose keys.
private val letters=(KeyEvent.KEYCODE_A..KeyEvent.KEYCODE_Z).toList().toIntArray()
private val typingKeys=letters+intArrayOf(KeyEvent.KEYCODE_SPACE,KeyEvent.KEYCODE_ENTER,KeyEvent.KEYCODE_DEL)

internal fun typingKeyboard(virtual:Boolean,enabled:Boolean,sources:Int,keyboardType:Int,
                            probe:((IntArray)->BooleanArray)?=null):Boolean {
    if(virtual || !enabled || (sources and InputDevice.SOURCE_KEYBOARD)!=InputDevice.SOURCE_KEYBOARD ||
        keyboardType!=InputDevice.KEYBOARD_TYPE_ALPHABETIC) return false
    // Keep Android's classification if the driver cannot enumerate its keys.
    val keys=try { probe?.invoke(typingKeys) } catch(_:RuntimeException) { null }
    if(keys==null || keys.size!=typingKeys.size || keys.none { it }) return true
    return letters.indices.count { keys[it] }>=2 && (letters.size until keys.size).any { keys[it] }
}

private fun Context.hasTypingKeyboard():Boolean {
    val input=getSystemService(InputManager::class.java)
    return input.inputDeviceIds.any { id ->
        val device=input.getInputDevice(id) ?: return@any false
        typingKeyboard(device.isVirtual,Build.VERSION.SDK_INT<27 || device.isEnabled,
            device.sources,device.keyboardType) { device.hasKeys(*it) }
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
internal fun View.showSessionKeyboard(scan:()->Boolean={ context.hasTypingKeyboard() }) {
    if(!isAttachedToWindow || !isShown || !requestFocus()) return
    post {
        if(!isAttachedToWindow || !isShown || !hasWindowFocus() || !isFocused || scan()) return@post
        // Let Android coordinate IME visibility with the focused window. A
        // bare showSoftInput call can race the editor's input connection.
        SoftwareKeyboardControllerCompat(this).show()
    }
}
