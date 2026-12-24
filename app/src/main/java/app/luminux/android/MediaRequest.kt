package app.luminux.android

import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.util.concurrent.atomic.AtomicLong

internal enum class MediaAction(val token:String) { CUBE("vulkan"), GEARS("opengl"), SOUND("audio") }
internal enum class MediaResult { COMPLETE, FAILED, NO_REPLY, TIMEOUT, UNWRITABLE }

// Each launch has its own private directory. Each tap gets a fresh name.
// No guest-controlled content, commands or symlinks are read by Android.
internal class MediaRequests(private val dir:File) {
    private val sequence=AtomicLong()

    suspend fun refresh(rate:Int):MediaResult {
        require(rate in 1..500)
        return submitToken("refresh-$rate",8000) {}
    }

    suspend fun submit(action:MediaAction,timeoutMs:Long=16000,onStarted:()->Unit):MediaResult=
        submitToken(action.token,timeoutMs,onStarted)

    private suspend fun submitToken(token:String,timeoutMs:Long,onStarted:()->Unit):MediaResult {
        val name="test-$token-${sequence.incrementAndGet()}"
        fun path(state:String)=File(dir,"$name.$state").toPath()
        fun seen(state:String)=Files.isRegularFile(path(state),NOFOLLOW_LINKS)
        var started=false
        try {
            Files.createFile(path("request"))
        } catch(_:Exception) {
            return MediaResult.UNWRITABLE
        }
        try {
            return withTimeoutOrNull<MediaResult>(timeoutMs) {
                var result:MediaResult?=null
                while(result==null) {
                    if(!started && seen("running")) {
                        started=true
                        onStarted()
                    }
                    result=when {
                        seen("failed") -> MediaResult.FAILED
                        seen("done") -> MediaResult.COMPLETE
                        else -> { delay(100); null }
                    }
                }
                result
            } ?: if(started || seen("busy")) MediaResult.TIMEOUT else MediaResult.NO_REPLY
        } finally {
            for(state in listOf("request","done","failed")) runCatching { Files.deleteIfExists(path(state)) }
        }
    }
}

internal fun MediaResult.problem(tool:String):String?=when(this) {
    MediaResult.UNWRITABLE -> "Could not send the test. Check free storage and restart LXQt."
    MediaResult.NO_REPLY -> "Linux did not acknowledge the test. Restart LXQt and retry."
    MediaResult.TIMEOUT -> "$tool timed out. Check the session log."
    MediaResult.FAILED -> "$tool failed in Linux. Check the session log."
    MediaResult.COMPLETE -> null
}
