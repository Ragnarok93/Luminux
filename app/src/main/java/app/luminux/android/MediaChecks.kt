package app.luminux.android

import android.media.AudioDeviceInfo

// Sample the incoming desktop only during the demo. Ignore cursor events,
// small changes such as a blinking caret, and a single window appearing.
// This measures desktop movement, not GPU performance or window identity.
internal class DesktopMotion {
    private var previous:IntArray?=null
    @Volatile var observations=0
        private set
    @Volatile var updates=0
        private set
    val moving get()=updates>=3

    fun observe(pixels:IntArray,width:Int)=observe(pixels.size,width) { pixels[it] }
    // A stable channel permutation or orientation preserves the motion test.
    fun observe(pixels:java.nio.IntBuffer,width:Int)=observe(pixels.capacity(),width) { pixels.get(it) }
    private inline fun observe(length:Int,width:Int,pixelAt:(Int)->Int) {
        if(moving) return
        val count=((width+7)/8)*((length/width+7)/8)
        val old=previous?.takeIf { it.size==count }
        // Compare with the last *significant* change. At high refresh rates
        // gears can move too little between adjacent frames to reach the
        // threshold. Repeated frames or toggling one pixel still never count.
        if(old!=null) {
            observations++
            var changed=0
            var index=0
            scan@ for(row in 0 until length step width*8) {
                for(x in 0 until width step 8) {
                    if(((old[index++] xor pixelAt(row+x)) and 0xf8f8f8)!=0 && ++changed>=24) break@scan
                }
            }
            if(changed<24) return
            updates++
            if(moving) return
        }
        val samples=old ?: IntArray(count).also { previous=it; updates=0; observations=1 }
        var index=0
        for(row in 0 until length step width*8) {
            for(x in 0 until width step 8) samples[index++]=pixelAt(row+x)
        }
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

// A preference can be accepted and still be overridden by Android policy.
// Confirm the same route across two playback-head readings on this track.
internal class PlaybackRoute {
    private var previousDevice:Int?=null
    private var previousHead=0

    fun observe(requested:Int?,accepted:Boolean,actual:Int?,type:Int?,head:Int):String {
        val advancing=actual!=null && actual==previousDevice && head-previousHead>0
        previousHead=head
        previousDevice=actual
        val output=when {
            actual==null -> "Waiting for Android output"
            advancing -> "Playback advancing · "+outputLabel(type)
            else -> "Android route · "+outputLabel(type)
        }
        return when {
            requested!=null && !accepted -> "$output · Preference declined"
            requested!=null && actual!=null && requested!=actual -> "$output · Android selected a different output"
            else -> output
        }
    }
}
