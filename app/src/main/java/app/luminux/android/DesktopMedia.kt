package app.luminux.android

import android.content.Context
import android.media.*
import android.os.SystemClock
import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants.*
import androidx.compose.runtime.*
import kotlinx.coroutines.*
import java.io.File
import java.io.FileDescriptor
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.sin

// API 26 lacks the Java constant. The Linux ARM64 ABI uses octal 02000000.
internal val closeOnExecFlag:Int
    get()=if(android.os.Build.VERSION.SDK_INT>=27) O_CLOEXEC else 0x80000

private fun softwareRenderer(name:String)=listOf("llvmpipe","lavapipe","softpipe","swrast","swiftshader","software")
    .any { name.contains(it,true) }

internal data class GraphicsReport(val renderer:String,val detail:String,val hardware:Boolean) {
    val verdict get()=when {
        hardware -> "GPU verified"
        softwareRenderer(renderer) -> "CPU rendering"
        else -> "Unverified"
    }
}

internal fun graphicsReport(raw:String,requested:Boolean):GraphicsReport {
    val lines=raw.lineSequence().take(2).toList()
    val reason=lines.firstOrNull()
    val name=lines.getOrNull(1).orEmpty().filter { it in ' '..'~' }.take(150).trim()
    val software=softwareRenderer(name)
    val hardware=requested && reason=="accelerated" && name.isNotEmpty() && !software
    val detail=when {
        hardware -> "Direct rendering confirmed by guest GLX"
        name.isEmpty() -> "OpenGL unverified. Run Install LXQt again to update the guest tools."
        !requested -> "Software rendering selected"
        reason=="no-node" -> "Software fallback · No accessible DRM render node"
        reason=="no-dri3" -> "Software fallback · This X server lacks DRI3"
        else -> "Software fallback · Driver acceleration unavailable"
    }
    return GraphicsReport(name.ifBlank { "Unknown renderer" },detail,hardware)
}

internal fun vulkanReport(raw:String,requested:Boolean):GraphicsReport {
    val lines=raw.lineSequence().drop(3).take(2).toList()
    val result=lines.firstOrNull()
    val selected=lines.getOrNull(1).orEmpty().filter { it in ' '..'~' }.take(150).trim()
    val name=selected.substringBeforeLast(", type: ").trim()
    val type=selected.substringAfterLast(", type: ","").lowercase()
    val cpu=softwareRenderer(name)
    val hardware=requested && result in setOf("adreno","xclipse") && name.isNotEmpty() && !cpu &&
        type in setOf("integratedgpu","discretegpu")
    val detail=when {
        hardware && result=="adreno" -> "Turnip · KGSL · X11 presentation verified"
        hardware -> "RADV Xclipse · X11 presentation verified"
        result=="missing" || result==null -> "Run Install LXQt to add Vulkan tools and drivers."
        result=="software-disabled" && cpu -> "Lavapipe · Software rendering selected"
        result=="software-no-node" && cpu -> "Lavapipe · No compatible GPU device available"
        result=="software-driver" && cpu -> "Lavapipe · The hardware driver could not present frames"
        else -> "Vulkan presentation unverified. Check the session log."
    }
    return GraphicsReport(name.ifBlank { "Unavailable" },detail,hardware)
}

internal fun runtimeReport(raw:String):String? = when(raw.lineSequence().elementAtOrNull(5)) {
    "shared" -> "Native chroot · Shared Android process IDs"
    "private" -> "Native chroot · Private process IDs"
    "proot" -> "PRoot · No root required"
    else -> null
}

internal fun stereoChime():ByteArray {
    val rate=48000
    val samples=rate/2
    val bytes=samples*4
    val buffer=ByteBuffer.allocate(44+bytes).order(ByteOrder.LITTLE_ENDIAN)
    buffer.put("RIFF".toByteArray()).putInt(bytes+36).put("WAVEfmt ".toByteArray())
    buffer.putInt(16).putShort(1).putShort(2).putInt(rate).putInt(rate*4).putShort(4).putShort(16)
    buffer.put("data".toByteArray()).putInt(bytes)
    repeat(samples) { i ->
        val position=i%(samples/2)
        val envelope=sin(PI*position/(samples/2))
        val frequency=if(i<samples/2) 523.25 else 659.25
        val amplitude=(6000*envelope*sin(2*PI*frequency*position/rate)).toInt().toShort()
        buffer.putShort(amplitude).putShort(amplitude)
    }
    return buffer.array()
}

internal class DesktopMedia(context:Context,private val dir:File,val audioEnabled:Boolean,private val gpu:Boolean) {
    private val manager=context.getSystemService(AudioManager::class.java)
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.IO)
    var runtime by mutableStateOf<String?>(null)
        private set
    var graphics by mutableStateOf<GraphicsReport?>(null)
        private set
    var vulkan by mutableStateOf<GraphicsReport?>(null)
        private set
    var demoReady by mutableStateOf(false)
        private set
    var demoError by mutableStateOf(false)
        private set
    var audioState by mutableStateOf(if(audioEnabled) "Waiting for PulseAudio" else "Disabled")
        private set
    var muted by mutableStateOf(false)
    var ready by mutableStateOf(false)
        private set
    var testError by mutableStateOf(false)
        private set
    fun playCube() {
        if(!demoReady) return
        demoReady=false
        scope.launch {
            demoError=runCatching { signal("test-vulkan","draw\n") }.isFailure
            delay(if(demoError) 1200L else 12000L)
            demoReady=true
        }
    }
    private fun signal(name:String,request:String) {
        val fd=Os.open(File(dir,name).path,O_WRONLY or O_NOFOLLOW or O_NONBLOCK or closeOnExecFlag,0)
        try {
            require(S_ISFIFO(Os.fstat(fd).st_mode))
            check(Os.write(fd,request.toByteArray(),0,request.length)==request.length)
        } finally { Os.close(fd) }
    }
    fun playTest() {
        if(!ready || muted) return
        scope.launch {
            testError=runCatching { signal("test-audio","play\n") }.isFailure
        }
    }
    private val attributes=AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build()

    internal fun applyGraphicsReport(raw:String,cubeAvailable:Boolean) {
        runtime=runtimeReport(raw)
        graphics=graphicsReport(raw,gpu)
        vulkan=vulkanReport(raw,gpu)
        demoReady=cubeAvailable
    }

    fun start() {
        scope.launch {
            try {
                val report=File(dir,"graphics")
                withTimeout(90000) { while(!report.exists()) delay(200) }
                val fd=Os.open(report.path,O_RDONLY or O_NONBLOCK or O_NOFOLLOW or closeOnExecFlag,0)
                val raw=try {
                    require(S_ISREG(Os.fstat(fd).st_mode))
                    val bytes=ByteArray(512)
                    val n=Os.read(fd,bytes,0,bytes.size)
                    String(bytes,0,n,Charsets.US_ASCII)
                } finally { Os.close(fd) }
                applyGraphicsReport(raw,File(dir,"test-vulkan").exists())
            } catch(e:Exception) {
                if(isActive) { graphics=graphicsReport("",gpu);vulkan=vulkanReport("",gpu) }
            }
        }
        if(audioEnabled) scope.launch {
            try {
                val fifo=File(dir,"audio.pcm")
                withTimeout(90000) { while(!fifo.exists()) delay(250) }
                val fd=Os.open(fifo.path,O_RDONLY or O_NONBLOCK or O_NOFOLLOW or closeOnExecFlag,0)
                try {
                    require(S_ISFIFO(Os.fstat(fd).st_mode))
                    ready=true
                    stream(fd)
                } finally { Os.close(fd) }
            } catch(e:Exception) {
                if(isActive) audioState="Unavailable · Run Install LXQt again or check Log"
            } finally { ready=false }
        }
    }

    fun stop() { scope.cancel() }

    private fun newTrack():AudioTrack {
        val min=AudioTrack.getMinBufferSize(48000,AudioFormat.CHANNEL_OUT_STEREO,AudioFormat.ENCODING_PCM_16BIT)
        check(min>0)
        return AudioTrack.Builder().setAudioAttributes(attributes)
            .setAudioFormat(AudioFormat.Builder().setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                .setSampleRate(48000).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
            .setTransferMode(AudioTrack.MODE_STREAM).setBufferSizeInBytes(maxOf(min,7680)).build()
    }

    private suspend fun stream(fd:FileDescriptor) {
        // Consume in 10 ms blocks. Keep the pipe moving at real time when muted
        // so unmuting cannot replay stale audio or stall the guest sound server.
        val buffer=ByteArray(1920)
        var count=0
        var track:AudioTrack?=null
        var lastSound=0L
        var focus:AudioFocusRequest?=null
        val focused=java.util.concurrent.atomic.AtomicBoolean(false)
        fun release() {
            track?.release()
            track=null
            focus?.let { manager.abandonAudioFocusRequest(it) }
            focus=null
            focused.set(false)
        }
        audioState="Ready · 48 kHz stereo"
        try {
            while(currentCoroutineContext().isActive) {
                if(track!=null && (muted || !focused.get() || SystemClock.elapsedRealtime()-lastSound>1500)) {
                    release()
                    audioState="Ready · 48 kHz stereo"
                }
                val n=try { Os.read(fd,buffer,count,buffer.size-count) }
                catch(e:ErrnoException) {
                    if(e.errno!=EAGAIN && e.errno!=EINTR) throw e
                    delay(6)
                    continue
                }
                if(n==0) { audioState="PulseAudio disconnected"; return }
                count+=n
                if(count<buffer.size) continue
                count=0
                val audible=buffer.any { it.toInt()!=0 }
                if(audible && !muted) {
                    lastSound=SystemClock.elapsedRealtime()
                    if(track==null) {
                        val request=AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                            .setAudioAttributes(attributes)
                            .setOnAudioFocusChangeListener { change ->
                                if(change<0) { focused.set(false); muted=true }
                            }.build()
                        if(manager.requestAudioFocus(request)!=AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                            muted=true
                            audioState="Audio focus unavailable"
                        } else {
                            focus=request
                            focused.set(true)
                            track=newTrack()
                            track?.play()
                            audioState="Playing · 48 kHz stereo"
                        }
                    }
                }
                val output=track
                if(output==null || muted) {
                    delay(10)
                } else {
                    var sent=0
                    while(sent<buffer.size && currentCoroutineContext().isActive && !muted) {
                        val wrote=output.write(buffer,sent,buffer.size-sent,AudioTrack.WRITE_NON_BLOCKING)
                        check(wrote>=0)
                        if(wrote==0) delay(3) else sent+=wrote
                    }
                }
            }
        } finally { release() }
    }
}
