package app.luminux.android

import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.util.concurrent.atomic.AtomicLong

internal enum class MediaAction(val token:String) { CUBE("vulkan"), GEARS("opengl"), SOUND("audio") }
internal enum class CubeMode(val label:String,val token:String) {
    FIFO("FIFO","vulkan-fifo"), MAILBOX("Mailbox","vulkan-mailbox"),
    MAILBOX_COPY("Mailbox with shared memory","vulkan-mailbox-copy")
}
internal enum class MediaResult { COMPLETE, FAILED, NO_REPLY, TIMEOUT, UNWRITABLE }

internal data class CubeAttempts(val native:String?,val xcb:String?) {
    fun describe(wayland:Boolean):String=listOfNotNull(
        native?.let { "Native Wayland $it" },
        xcb?.let { (if(wayland) "Xwayland" else "X11")+" $it" }
    ).joinToString(" → ")

    companion object {
        // Only consume fixed, per-request status markers. Never include
        // guest log text or paths in diagnostics.
        fun take(dir:File,name:String):CubeAttempts {
            val pattern=Regex(Regex.escape(name)+"\\.(wayland|xcb)-(ok|[0-9]{1,3})")
            val outcomes=mutableMapOf<String,String>()
            Files.newDirectoryStream(dir.toPath()).use { files ->
                for(path in files) {
                    val match=pattern.matchEntire(path.fileName.toString()) ?: continue
                    if(!Files.isRegularFile(path,NOFOLLOW_LINKS)) continue
                    val (backend,code)=match.destructured
                    val result=when {
                        code=="ok" -> "finished"
                        code.toInt() in 0..255 -> "exited early (code ${code.toInt()})"
                        else -> continue
                    }
                    outcomes[backend]=result
                    Files.deleteIfExists(path)
                }
            }
            return CubeAttempts(outcomes["wayland"],outcomes["xcb"])
        }
    }
}

// Each launch has its own private directory. Each tap gets a fresh name.
// No guest-controlled content, commands or symlinks are read by Android.
internal class MediaRequests(private val dir:File) {
    private val sequence=AtomicLong()
    var cubeAttempts:CubeAttempts?=null
        private set

    suspend fun refresh(rate:Int):MediaResult {
        require(rate in 1..500)
        return submitToken("refresh-$rate",8000) {}
    }

    suspend fun submit(action:MediaAction,timeoutMs:Long=if(action==MediaAction.CUBE) 28000 else 16000,onStarted:()->Unit):MediaResult=
        submitToken(action.token,timeoutMs,onStarted)

    suspend fun copyGears(onStarted:()->Unit):MediaResult=submitToken("opengl-copy",16000,onStarted)

    suspend fun timedCube(mode:CubeMode,onStarted:()->Unit):MediaResult=submitToken(mode.token,16000,onStarted)

    private suspend fun submitToken(token:String,timeoutMs:Long,onStarted:()->Unit):MediaResult {
        val name="test-$token-${sequence.incrementAndGet()}"
        fun path(state:String)=File(dir,"$name.$state").toPath()
        fun seen(state:String)=Files.isRegularFile(path(state),NOFOLLOW_LINKS)
        val cube=token==MediaAction.CUBE.token || CubeMode.entries.any { it.token==token }
        if(cube) cubeAttempts=null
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
            if(cube) cubeAttempts=runCatching { CubeAttempts.take(dir,name) }.getOrNull()
            for(state in listOf("request","done","failed")) runCatching { Files.deleteIfExists(path(state)) }
        }
    }
}

internal fun MediaResult.problem(tool:String):String?=when(this) {
    MediaResult.UNWRITABLE -> "Could not send the test. Check free storage and restart the desktop."
    MediaResult.NO_REPLY -> "Linux did not acknowledge the test. Restart the desktop and retry."
    MediaResult.TIMEOUT -> "$tool timed out. Check the session log."
    MediaResult.FAILED -> "$tool failed in Linux. Check the session log."
    MediaResult.COMPLETE -> null
}
