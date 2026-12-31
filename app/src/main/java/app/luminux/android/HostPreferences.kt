// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.Activity
import android.content.Intent
import android.content.IntentFilter
import android.hardware.input.InputManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import android.os.PowerManager
import android.provider.Settings.System as SystemSettings
import android.text.format.DateFormat
import android.view.InputDevice
import android.view.WindowManager.LayoutParams
import java.util.WeakHashMap
import kotlin.math.roundToInt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

// Values sent to Linux never include device names, addresses or settings text.
// The caller authorizes the action and performs service/provider calls on IO.
internal object HostPreferences {
    private const val UNKNOWN="Unavailable"
    private const val DENIED="Android did not allow this change."
    private const val KEEP=LayoutParams.FLAG_KEEP_SCREEN_ON
    private const val MUSIC=AudioManager.STREAM_MUSIC

    // Only these exact writes can reach SettingsProvider. Android retains
    // ownership of special access, which can be revoked during a session.
    @Suppress("DEPRECATION") // Legacy system touch feedback setting, where present.
    private val writes=mapOf(
        "rotation-on" to (SystemSettings.ACCELEROMETER_ROTATION to 1),
        "rotation-off" to (SystemSettings.ACCELEROMETER_ROTATION to 0),
        "timeout-30" to (SystemSettings.SCREEN_OFF_TIMEOUT to 30_000),
        "timeout-120" to (SystemSettings.SCREEN_OFF_TIMEOUT to 120_000),
        "timeout-600" to (SystemSettings.SCREEN_OFF_TIMEOUT to 600_000),
        "adaptive-on" to (SystemSettings.SCREEN_BRIGHTNESS_MODE to SystemSettings.SCREEN_BRIGHTNESS_MODE_AUTOMATIC),
        "adaptive-off" to (SystemSettings.SCREEN_BRIGHTNESS_MODE to SystemSettings.SCREEN_BRIGHTNESS_MODE_MANUAL),
        "haptics-on" to (SystemSettings.HAPTIC_FEEDBACK_ENABLED to 1),
        "haptics-off" to (SystemSettings.HAPTIC_FEEDBACK_ENABLED to 0),
        "touchsound-on" to (SystemSettings.SOUND_EFFECTS_ENABLED to 1),
        "touchsound-off" to (SystemSettings.SOUND_EFFECTS_ENABLED to 0),
        "clock-12" to (SystemSettings.TIME_12_24 to 12),
        "clock-24" to (SystemSettings.TIME_12_24 to 24)
    )
    private val volumes=mapOf("volume-up" to AudioManager.ADJUST_RAISE,
        "volume-down" to AudioManager.ADJUST_LOWER,"mute" to AudioManager.ADJUST_MUTE,
        "unmute" to AudioManager.ADJUST_UNMUTE)

    private fun onOff(value:Boolean)=if(value) "On" else "Off"
    private fun read(block:()->String)=try { block() } catch(_:Exception) { UNKNOWN }
    private fun volume(audio:AudioManager):String {
        if(audio.isVolumeFixed) return "Fixed by Android"
        if(audio.isStreamMute(MUSIC)) return "Muted"
        val max=audio.getStreamMaxVolume(MUSIC)
        if(max<=0) return UNKNOWN
        return "${(100f*audio.getStreamVolume(MUSIC)/max).roundToInt()}%"
    }

    private fun output(audio:AudioManager):String {
        // Query the media route, not the phone call route or an arbitrary
        // connected device. Older releases don't expose this public query.
        if(Build.VERSION.SDK_INT<33) return "Android default"
        val media=AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build()
        val paths=audio.getAudioDevicesForAttributes(media).map {
            when(it.type) {
                AudioDeviceInfo.TYPE_BUILTIN_SPEAKER,AudioDeviceInfo.TYPE_BUILTIN_SPEAKER_SAFE -> "Speaker"
                AudioDeviceInfo.TYPE_BUILTIN_EARPIECE -> "Earpiece"
                AudioDeviceInfo.TYPE_WIRED_HEADSET,AudioDeviceInfo.TYPE_WIRED_HEADPHONES -> "Wired headset"
                AudioDeviceInfo.TYPE_HDMI,AudioDeviceInfo.TYPE_HDMI_ARC,AudioDeviceInfo.TYPE_HDMI_EARC -> "HDMI"
                AudioDeviceInfo.TYPE_USB_ACCESSORY,AudioDeviceInfo.TYPE_USB_DEVICE,AudioDeviceInfo.TYPE_USB_HEADSET -> "USB"
                AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
                AudioDeviceInfo.TYPE_BLE_HEADSET,AudioDeviceInfo.TYPE_BLE_SPEAKER,
                AudioDeviceInfo.TYPE_BLE_BROADCAST,AudioDeviceInfo.TYPE_HEARING_AID -> "Bluetooth"
                else -> "Other output"
            }
        }.distinct()
        return paths.take(3).joinToString(", ").ifEmpty { UNKNOWN }
    }

    private fun inputs(activity:Activity):String {
        val manager=activity.getSystemService(InputManager::class.java) ?: return UNKNOWN
        val devices=manager.inputDeviceIds.map { manager.getInputDevice(it) }.filterNotNull().filterNot { it.isVirtual }
        return buildList {
            if(devices.any { it.keyboardType==InputDevice.KEYBOARD_TYPE_ALPHABETIC }) add("Keyboard")
            if(devices.any { it.supportsSource(InputDevice.SOURCE_TOUCHPAD) }) add("Touchpad")
            if(devices.any { it.supportsSource(InputDevice.SOURCE_MOUSE) &&
                    !it.supportsSource(InputDevice.SOURCE_TOUCHPAD) }) add("Mouse")
            if(devices.any { it.supportsSource(InputDevice.SOURCE_TOUCHSCREEN) }) add("Touchscreen")
        }.joinToString(", ").ifEmpty { "None detected" }
    }

    private fun battery(activity:Activity):String {
        val intent=activity.registerReceiver(null,IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return UNKNOWN
        val reading=BatteryReading.phone(intent) ?: return UNKNOWN
        return "${reading.percent}%" + when(reading.state) {
            1 -> " discharging"
            2 -> " charging"
            3 -> " full"
            4 -> " not charging"
            else -> ""
        }
    }

    private fun thermal(power:PowerManager):String {
        if(Build.VERSION.SDK_INT<29) return UNKNOWN
        return when(power.currentThermalStatus) {
            PowerManager.THERMAL_STATUS_NONE -> "Normal"
            PowerManager.THERMAL_STATUS_LIGHT -> "Light"
            PowerManager.THERMAL_STATUS_MODERATE -> "Moderate"
            PowerManager.THERMAL_STATUS_SEVERE -> "Severe"
            PowerManager.THERMAL_STATUS_CRITICAL -> "Critical"
            PowerManager.THERMAL_STATUS_EMERGENCY -> "Emergency"
            PowerManager.THERMAL_STATUS_SHUTDOWN -> "Shutdown"
            else -> UNKNOWN
        }
    }

    private fun display(activity:Activity):String {
        val display=activity.window.decorView.display ?: return UNKNOWN
        val mode=display.mode
        val current=display.refreshRate.roundToInt()
        val peak=display.supportedModes.filter { it.physicalWidth==mode.physicalWidth &&
            it.physicalHeight==mode.physicalHeight }.maxOfOrNull { it.refreshRate.roundToInt() }
        return "${mode.physicalWidth}x${mode.physicalHeight} $current Hz" +
            if(peak!=null && peak>current) " ($peak Hz max)" else ""
    }

    private fun brightness(level:Float)=if(level<0f) "Android default" else "Window ${(level*100).roundToInt()}%"
    private fun awake(attrs:LayoutParams)=attrs.flags and KEEP!=0

    suspend fun status(activity:Activity):Map<String,String> {
        val resolver=activity.contentResolver
        fun setting(name:String)=read {
            when(SystemSettings.getInt(resolver,writes.getValue("$name-on").first)) {
                0 -> "Off"
                1 -> "On"
                else -> UNKNOWN
            }
        }
        val result=withContext(Dispatchers.Main.immediate) {
            mutableMapOf("display" to read { display(activity) },
                "brightness" to read { brightness(activity.window.attributes.screenBrightness) },
                "awake" to read { onOff(awake(activity.window.attributes)) })
        }
        fun audio()=checkNotNull(activity.getSystemService(AudioManager::class.java))
        fun power()=checkNotNull(activity.getSystemService(PowerManager::class.java))
        result["volume"]=read { volume(audio()) }
        result["output"]=read { output(audio()) }
        result["battery"]=read { battery(activity) }
        result["thermal"]=read { thermal(power()) }
        result["saver"]=read { onOff(power().isPowerSaveMode) }
        result["input"]=read { inputs(activity) }
        result["clock"]=read { if(DateFormat.is24HourFormat(activity)) "24-hour" else "12-hour" }
        result["timeout"]=read {
            val seconds=SystemSettings.getInt(resolver,SystemSettings.SCREEN_OFF_TIMEOUT)/1000
            when {
                seconds<=0 -> UNKNOWN
                seconds%60==0 -> "${seconds/60} min"
                else -> "$seconds sec"
            }
        }
        for(key in listOf("adaptive","rotation","haptics","touchsound")) result[key]=setting(key)
        return result
    }

    // Window overrides belong only to the foreground desktop. Track just
    // the two fields we changed and leave other window policies alone.
    private class Overrides(val brightness:Float,val awake:Boolean) {
        var lastBrightness:Float?=null
        var lastAwake:Boolean?=null
    }
    private val windows=WeakHashMap<Activity,Overrides>() // main thread only

    fun restore(activity:Activity) {
        val previous=windows.remove(activity) ?: return
        val window=activity.window
        val attrs=window.attributes
        if(previous.lastBrightness==attrs.screenBrightness) attrs.screenBrightness=previous.brightness
        if(previous.lastAwake==awake(attrs))
            attrs.flags=if(previous.awake) attrs.flags or KEEP else attrs.flags and KEEP.inv()
        window.attributes=attrs
    }

    private fun windowAction(activity:Activity,action:String,system:Float):String {
        if(activity.isFinishing || activity.isDestroyed) return DENIED
        val window=activity.window
        val attrs=window.attributes
        val previous=windows.getOrPut(activity) { Overrides(attrs.screenBrightness,awake(attrs)) }
        if(action=="awake-on" || action=="awake-off") {
            val enabled=action=="awake-on"
            if(enabled) window.addFlags(KEEP) else window.clearFlags(KEEP)
            previous.lastAwake=enabled
            return if(awake(window.attributes)==enabled) "Keep awake ${onOff(enabled)}" else DENIED
        }
        val start=attrs.screenBrightness.takeIf { it>=0f } ?: system
        val level=when(action) {
            "brightness-reset" -> previous.brightness
            "brighter" -> (start+.1f).coerceIn(.05f,1f)
            "dimmer" -> (start-.1f).coerceIn(.05f,1f)
            else -> return DENIED
        }
        attrs.screenBrightness=level
        window.attributes=attrs
        previous.lastBrightness=level
        return brightness(window.attributes.screenBrightness)
    }

    suspend fun apply(activity:Activity,action:String):String {
        currentCoroutineContext().ensureActive()
        val resolver=activity.contentResolver
        if(action in setOf("brighter","dimmer","brightness-reset","awake-on","awake-off")) {
            val system=if(action=="brighter" || action=="dimmer") runCatching {
                SystemSettings.getInt(resolver,SystemSettings.SCREEN_BRIGHTNESS,128).coerceIn(0,255)/255f
            }.getOrDefault(.5f) else 0f
            return withContext(Dispatchers.Main.immediate) {
                try { windowAction(activity,action,system) } catch(_:RuntimeException) { DENIED }
            }
        }
        return try {
            val direction=volumes[action]
            if(direction!=null) {
                val audio=activity.getSystemService(AudioManager::class.java) ?: return UNKNOWN
                if(audio.isVolumeFixed) return "Fixed by Android"
                audio.adjustStreamVolume(MUSIC,direction,0)
                return "Media volume ${volume(audio)}"
            }
            val (key,value)=writes[action] ?: return "Unknown control"
            if(!SystemSettings.canWrite(activity)) return "write-access"
            if(SystemSettings.putInt(resolver,key,value) && SystemSettings.getInt(resolver,key)==value)
                "Android preference updated." else DENIED
        } catch(_:Exception) { DENIED }
    }
}
