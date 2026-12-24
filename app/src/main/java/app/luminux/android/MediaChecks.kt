package app.luminux.android

import android.media.AudioDeviceInfo

// Sample the incoming desktop only during the demo. Ignore cursor events,
// small changes such as a blinking caret, and a single window appearing.
// This measures desktop movement, not GPU performance or window identity.
internal class DesktopMotion {
    private var previous:IntArray?=null
    @Volatile var updates=0
        private set
    val moving get()=updates>=3

    fun observe(pixels:IntArray,width:Int) {
        if(moving) return
        val old=previous
        val samples=old ?: IntArray(((width+7)/8)*((pixels.size/width+7)/8)).also { previous=it }
        var changed=0
        var index=0
        for(row in pixels.indices step width*8) {
            for(x in 0 until width step 8) {
                val pixel=pixels[row+x]
                if(old!=null && ((samples[index] xor pixel) and 0xf8f8f8) != 0) changed++
                samples[index++]=pixel
            }
        }
        if(changed>=24) updates++
    }
}

// Only the audio thread writes a test. A new AudioTrack starts at frame zero.
// Avoid reporting playback just because Android accepted a buffered write.
internal class PlaybackCheck {
    @Volatile var received=false
    @Volatile var queued=false
        private set
    @Volatile var playedOn:String?=null
        private set
    private var target:Long?=null

    fun written(endFrame:Long) {
        if(target==null) target=endFrame
        queued=true
    }
    fun released() { target=null }
    fun observe(head:Int,route:()->String) {
        val end=target ?: return
        // The playback head wraps at 2^32. Compare within half a cycle.
        if(playedOn==null && head-end.toInt()>=0) playedOn=route()
    }

    fun result(error:String?,muted:Boolean,volume:Int):String = when {
        error!=null -> error
        muted -> "Audio muted or focus lost. Unmute and retry."
        !received -> "Linux finished, but no sound reached Android."
        !queued -> "Audio reached Android but playback did not start."
        volume==0 -> "Android media volume is zero."
        playedOn==null -> "Android buffered audio but playback did not advance. Check the output and retry."
        else -> "Android playback advanced · $playedOn · Media volume $volume"
    }
}

internal fun outputLabel(type:Int?):String=when(type) {
    AudioDeviceInfo.TYPE_BUILTIN_SPEAKER,AudioDeviceInfo.TYPE_BUILTIN_SPEAKER_SAFE -> "Speaker"
    AudioDeviceInfo.TYPE_BUILTIN_EARPIECE -> "Earpiece"
    AudioDeviceInfo.TYPE_WIRED_HEADSET,AudioDeviceInfo.TYPE_WIRED_HEADPHONES -> "Wired audio"
    AudioDeviceInfo.TYPE_USB_HEADSET,AudioDeviceInfo.TYPE_USB_DEVICE,AudioDeviceInfo.TYPE_USB_ACCESSORY -> "USB audio"
    AudioDeviceInfo.TYPE_HDMI,AudioDeviceInfo.TYPE_HDMI_ARC,AudioDeviceInfo.TYPE_HDMI_EARC -> "HDMI"
    AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
    AudioDeviceInfo.TYPE_BLE_HEADSET,AudioDeviceInfo.TYPE_BLE_SPEAKER,AudioDeviceInfo.TYPE_BLE_BROADCAST -> "Bluetooth"
    else -> "Other or unknown output"
}
