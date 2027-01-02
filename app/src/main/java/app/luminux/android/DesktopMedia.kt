package app.luminux.android

import android.content.Context
import android.media.*
import android.os.SystemClock
import android.net.LocalSocket
import android.net.LocalSocketAddress
import android.system.Os
import android.system.OsConstants.*
import androidx.compose.runtime.*
import kotlinx.coroutines.*
import java.io.File
import java.io.InputStream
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
    val zink=name.contains("zink",true)
    val hardware=requested && name.isNotEmpty() && !software && when {
        zink -> reason=="zink" && vulkanReport(raw,requested).hardware
        else -> reason=="accelerated"
    }
    val detail=when {
        hardware && zink -> "Mesa Zink · OpenGL over hardware Vulkan"
        reason=="zink-failed" && name.isEmpty() -> "Outer GLX unverified. Check the separate Cutefish and app results."
        reason=="zink-off" -> "Software fallback · Zink disabled"
        reason=="zink-failed" -> "Software fallback · Zink could not confirm acceleration"
        zink -> "Zink hardware rendering unverified"
        hardware -> "Direct rendering confirmed by guest GLX"
        name.isEmpty() -> "OpenGL unverified. Rerun desktop setup to update the guest tools."
        !requested -> "Software rendering selected"
        reason=="no-node" -> "Software fallback · No accessible DRM render node"
        reason=="no-dri3" -> "Software fallback · This X server lacks DRI3"
        else -> "Software fallback · Driver acceleration unavailable"
    }
    return GraphicsReport(name.ifBlank { "Unknown renderer" },detail,hardware)
}

// Keep the verified Vulkan WSI separate from the desktop compositor.
// Only allowlisted diagnostic labels can be included in copied results.
internal data class WaylandReport(val api:String,val compositor:String,val buffers:String,val gpuCompositor:Boolean=false)
internal fun waylandReport(raw:String,requested:Boolean):WaylandReport? {
    val lines=raw.lines()
    if(lines.getOrNull(2)!="labwc") return null
    val api=when(lines.getOrNull(8)) {
        "wayland" -> "Native Wayland"
        "xcb" -> "Xwayland"
        else -> "Unverified"
    }
    val buffers=when {
        api=="Xwayland" -> "XCB fallback"
        api!="Native Wayland" -> "Unverified"
        lines.getOrNull(9)=="dmabuf" -> "DMA-BUF"
        lines.getOrNull(9)=="shm" -> "Shared memory"
        else -> "Unverified"
    }
    val verified=lines.getOrNull(7)=="vulkan" && buffers=="DMA-BUF" && lines.getOrNull(3)=="xclipse" &&
        vulkanReport(raw,requested).hardware
    val composition=when(lines.getOrNull(7)) {
        "pixman" -> "Pixman · CPU"
        "no-drm" -> "Pixman · No compatible DRM device"
        "fallback-labwc" -> "Pixman · Vulkan compositor did not start"
        "fallback-output" -> "Pixman · Vulkan output setup failed"
        "fallback-present" -> "Pixman · Vulkan cube preflight failed"
        "fallback-gpu" -> "Pixman · No hardware Vulkan device confirmed"
        "fallback-dmabuf" -> "Pixman · Cube did not confirm DMA-BUF"
        "fallback-capture" -> "Pixman · DMA-BUF capture check failed"
        "fallback" -> "Pixman · Vulkan startup check failed"
        "vulkan" -> if(verified) "Vulkan · GPU" else "Unverified"
        else -> "Unverified"
    }
    return WaylandReport(api,composition,buffers,verified)
}

internal fun vulkanReport(raw:String,requested:Boolean):GraphicsReport {
    val lines=raw.lineSequence().drop(3).take(2).toList()
    val result=lines.firstOrNull()
    val selected=lines.getOrNull(1).orEmpty().filter { it in ' '..'~' }.take(150).trim()
    val name=selected.substringBeforeLast(", type: ").trim()
    val type=selected.substringAfterLast(", type: ","").lowercase()
    val cpu=softwareRenderer(name)
    val backend=if(raw.lineSequence().elementAtOrNull(2)=="labwc") {
        when(raw.lineSequence().elementAtOrNull(8)) {
            "wayland" -> "Wayland"
            "xcb" -> "Xwayland"
            else -> null
        }
    } else "X11"
    val hardware=backend!=null && requested && result in setOf("adreno","xclipse") && name.isNotEmpty() && !cpu &&
        type in setOf("integratedgpu","discretegpu")
    val detail=when {
        hardware && result=="adreno" -> "Turnip · KGSL · $backend presentation verified"
        hardware -> "RADV Xclipse · $backend presentation verified"
        result=="missing" || result==null -> "Run desktop setup to add Vulkan tools and drivers."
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

internal data class DemoOutcome(val result:MediaResult,val motion:DesktopMotion,val metrics:String?) {
    fun retryGears(copyAvailable:Boolean,connected:Boolean)=copyAvailable && connected && !motion.moving &&
        (result==MediaResult.FAILED || result==MediaResult.COMPLETE)

    fun describe(api:String,tool:String,connected:Boolean)=result.problem(tool) ?: when {
        motion.moving -> "$api test finished. Android received changing desktop frames."
        !connected -> "The desktop disconnected during the test. Check the session log."
        motion.observations==0 -> "$tool finished. No desktop frames arrived during the test."
        else -> "$tool finished. Android detected ${motion.updates} of 3 motion changes in ${motion.observations} frames."
    }
}

// The inner EGL renderer reports only after submitting its own first frame.
// A successful outer Vulkan or GLX probe is insufficient evidence on its own.
internal data class CutefishReport(val detail:String,val startupHz:Int?=null,val hardware:Boolean=false)

// Describe the tested launch route separately from the shell and per-app
// reports. An application may still select its own renderer.
internal fun cutefishClientSummary(raw:String,vk:String=""):String {
    val unknown="Unverified"
    return when(raw) {
        "software disabled\n" -> "Software · GPU acceleration off"
        "software missing\n" -> "Software · Driver or Vulkan probe unavailable"
        "software vk-failed\n" -> "Software · Wayland Vulkan presentation unverified"
        else -> {
            val gpu=when(raw.substringBefore(' ')) {
                "xclipse" -> "Xclipse"
                "adreno" -> "Adreno"
                else -> return unknown
            }
            val gl=when(raw.substringAfter(' ')) {
                "zink\n" -> "Zink frames passed"
                "zink-sync\n" -> "Zink frames passed after synchronized GPU retry"
                "zink-wsi\n" -> if(gpu=="Xclipse") "Zink frames passed with RADV Wayland presentation" else return unknown
                "zink-linear\n" -> if(gpu=="Xclipse") "Zink frames passed with linear GPU images" else return unknown
                "zink-cold-unverified\n" -> "App frames unverified · Hardware retry with shader cache disabled"
                "zink-wsi-unverified\n","zink-linear-unverified\n" ->
                    if(gpu=="Xclipse") "App frames unverified · Alternate hardware presentation" else return unknown
                "zink-off-cold\n" -> "Zink disabled · Vulkan cache disabled"
                "zink-unverified\n" -> "App frames unverified · Zink requested. Some windows may be blank."
                "zink-off\n" -> "Zink disabled"
                else -> return unknown
            }
            when(vk) {
                "hardware\n" -> "$gpu Vulkan frames passed · $gl"
                else -> "$gpu Vulkan frames unverified · $gl"
            }
        }
    }
}

internal fun cutefishReport(raw:String,zinkRequested:Boolean,hardwareVulkan:Boolean):CutefishReport {
    val unknown=CutefishReport("Renderer unverified")
    if(raw.length>256 || !raw.endsWith('\n')) return unknown
    val fields=raw.dropLast(1).split('\n')
    if(fields.size!=4) return unknown
    val (mode,reason,renderer,rate)=fields
    if(renderer.length>150 || renderer.any { it !in ' '..'~' }) return unknown
    val hz=rate.toIntOrNull()?.takeIf { it in 1..500 && it.toString()==rate } ?: return unknown
    val name=renderer.trim().takeIf { it.isNotEmpty() }
    if(mode=="zink") {
        if(!zinkRequested || !hardwareVulkan || name==null || !name.contains("zink",true) ||
            softwareRenderer(name)) return unknown
        val detail=when(reason) {
            "verified" -> "GPU verified · Mesa Zink over Vulkan"
            "synchronized" -> "GPU verified · Mesa Zink over Vulkan · Synchronized retry"
            else -> return unknown
        }
        return CutefishReport(detail,hz,true)
    }
    if(mode!="software") return unknown
    val explanation=when(reason) {
        "disabled" -> "GPU acceleration off"
        "zink-off" -> "Zink disabled"
        "unverified" -> "Hardware Vulkan unverified"
        else -> return unknown
    }
    val driver=when {
        name?.contains("llvmpipe",true)==true -> " · llvmpipe"
        name?.contains("softpipe",true)==true -> " · softpipe"
        else -> ""
    }
    return CutefishReport("Software EGL$driver · $explanation",hz)
}

internal enum class CutefishReadback(val label:String) {
    SYNC("Synchronous"), PBO("GLES PBO"), FALLBACK("Synchronous fallback")
}

internal data class CutefishStats(
    val hz:Int,val submitted:Long,val partial:Long,val pixels:Long,val fullPixels:Long,
    val directSamples:Long=0,val drawUs:Long=0,val readbackUs:Long=0,val deferred:Long=0,
    val mode:CutefishReadback?=null,val asyncSubmitted:Long=0,val asyncEnqueueUs:Long=0,
    val asyncFenceUs:Long=0,val asyncCoalesced:Long=0
) {
    fun summary():String=buildString {
        val percent=String.format(java.util.Locale.ROOT,"%.1f",100.0*pixels/fullPixels)
        appendLine("Cutefish clock · $hz Hz · $submitted frames submitted")
        append("Cutefish GL readback · $percent% of full frames · $partial/$submitted partial")
        mode?.let { append(" · ${it.label}") }
        fun mean(us:Long,count:Long)=String.format(java.util.Locale.ROOT,"%.2f ms",us/(1000.0*count))
        // Direct counters stay cumulative across fallback. Avoid averaging
        // mixed map and synchronous readback times or mixing fence samples.
        if(directSamples>0) {
            append("\nCutefish direct · ${mean(drawUs,directSamples)} draw")
            when(mode) {
                CutefishReadback.PBO -> append(" · ${mean(readbackUs,directSamples)} map and convert")
                CutefishReadback.FALLBACK -> Unit
                else -> append(" · ${mean(readbackUs,directSamples)} readback")
            }
            append(" · $directSamples timed · $deferred deferred")
        }
        if(asyncSubmitted>0) {
            append("\nCutefish PBO · $asyncSubmitted queued · ${mean(asyncEnqueueUs,asyncSubmitted)} enqueue")
            if(mode==CutefishReadback.PBO && directSamples>0)
                append(" · ${mean(asyncFenceUs,directSamples)} to fence detection (includes polling)")
            append(" · $asyncCoalesced coalesced")
        }
    }
}

internal fun cutefishStats(raw:String):CutefishStats? {
    if(raw.length>280 || !raw.endsWith('\n')) return null
    val fields=raw.dropLast(1).split('\n')
    if(fields.size!=5 && fields.size!=9 && fields.size!=14) return null
    val values=fields.map { token ->
        if(token.any { it !in '0'..'9' }) return null
        token.toLongOrNull() ?: return null
    }
    val (hz,submitted,partial,pixels,full)=values
    if(hz !in 1L..500L || submitted<1 || partial>submitted || full<submitted || pixels>full) return null
    if(values.size==5) return CutefishStats(hz.toInt(),submitted,partial,pixels,full)
    val samples=values[5]
    if(samples>submitted || (samples==0L && (values[6]!=0L || values[7]!=0L))) return null
    val stats=CutefishStats(hz.toInt(),submitted,partial,pixels,full,samples,values[6],values[7],values[8])
    if(values.size==9) return stats
    val mode=when(values[9]) {
        0L -> CutefishReadback.SYNC
        1L -> CutefishReadback.PBO
        2L -> CutefishReadback.FALLBACK
        else -> return null
    }
    val queued=values[10]
    if(mode==CutefishReadback.SYNC && queued!=0L) return null
    if(queued==0L && (values[11]!=0L || values[12]!=0L || values[13]!=0L)) return null
    if(mode==CutefishReadback.PBO && (queued<samples || (samples==0L && values[12]!=0L))) return null
    return stats.copy(mode=mode,asyncSubmitted=queued,asyncEnqueueUs=values[11],
        asyncFenceUs=values[12],asyncCoalesced=values[13])
}

// A launcher can report a request or failure. Only the browser itself can
// confirm its sandbox and the renderer it actually used. Keep all exported
// strings local to the app, even when the Linux installation is untrusted.
internal class BrowserReport private constructor(val name:String,val detail:String) {
    companion object {
        fun parse(raw:String):BrowserReport? {
            if(raw.length>48 || !raw.endsWith('\n')) return null
            val fields=raw.dropLast(1).split(' ')
            if(fields.size!=4) return null
            val name=when(fields[0]) {
                "chromium" -> "Chromium"
                "brave" -> "Brave"
                "vivaldi" -> "Vivaldi"
                else -> return null
            }
            val result=when(fields[1]) {
                "normal" -> "Sandbox requested · Check chrome://sandbox"
                "blocked" -> "Browser sandbox unavailable"
                "temporary" -> "Sandbox off · Temporary profile"
                "failed" -> "Launch failed"
                else -> return null
            }
            val renderer=when(fields[2]) {
                "vulkan" -> "ANGLE Vulkan requested for WebGL and GPU compositing · Check chrome://gpu"
                "software" -> "Software rendering requested"
                "retry" -> "Software rendering retry"
                "restricted" -> "GPU sandbox startup failed · Check chrome://gpu for fallback"
                else -> return null
            }
            val runtime=when(fields[3]) {
                "private" -> "Private process IDs"
                "shared" -> "Shared Android process IDs"
                "proot" -> "PRoot"
                else -> return null
            }
            val graphics=if(fields[1]=="normal" || fields[1]=="temporary") "\n$renderer" else ""
            return BrowserReport(name,"$runtime · $result$graphics")
        }
    }
}

internal fun reefSummary(raw:String):String? = applicationSummary(raw,false)
internal fun windowsSummary(raw:String):String? = applicationSummary(raw,true)

// A mapped window confirms presentation only. ArtCraft can still choose a CPU
// compositor. Never include a guest-provided app title or error text in exports.
internal fun artcraftSummary(raw:String):String? {
    if(raw.length>64 || !raw.endsWith('\n')) return null
    val fields=raw.dropLast(1).split(' ')
    if(fields.size!=5) return null
    val (slug,route,state,code,reason)=fields
    val name=when(slug) {
        "photocraft" -> "PhotoCraft"
        "vectorcraft" -> "VectorCraft"
        "filmcraft" -> "FilmCraft"
        "lightcraft" -> "LightCraft"
        "effectcraft" -> "EffectCraft"
        "designcraft" -> "DesignCraft"
        "pdfcraft" -> "PdfCraft"
        "anicraft" -> "AniCraft"
        "texturecraft" -> "TextureCraft"
        "materialcraft" -> "MaterialCraft"
        else -> return null
    }
    val request=when(route) {
        "xclipse" -> "Xclipse Vulkan requested"
        "adreno" -> "Adreno Vulkan requested"
        "software" -> "Software rendering requested"
        "retry" -> "Software retry requested"
        "gpu-retry" -> "GPU retry requested"
        "manual" -> "Custom renderer requested"
        else -> return null
    }
    val status=when(state) {
        "starting" -> "Starting"
        "mapped" -> "Window opened"
        "failed" -> "Launch failed"
        "exited" -> "Exited"
        else -> return null
    }
    val exit=code.toIntOrNull()?.takeIf { it in -64..255 && it.toString()==code } ?: return null
    val detail=when(reason) {
        "none" -> ""
        "graphics" -> "Graphics error"
        "wayland" -> "Wayland error"
        "memory" -> "Memory error"
        "library" -> "Library error"
        "panic" -> "Application panic"
        "signal" -> if(exit<0) "" else "Process signal"
        "other" -> "Unknown error"
        else -> return null
    }
    val active=state=="starting" || state=="mapped"
    val firstAttempt=active && (route=="retry" || route=="gpu-retry")
    if(active && !firstAttempt && (exit!=0 || reason!="none")) return null
    return buildString {
        append("$name · $status · $request")
        if(firstAttempt || state=="failed" || exit!=0 || reason!="none") {
            append(if(firstAttempt) " · First attempt " else " · ")
            append(if(exit<0) "signal ${-exit}" else "exit $exit")
            if(detail.isNotEmpty()) append(" · $detail")
        }
    }
}

internal fun filmcraftFallback(raw:String):String? {
    val cause=when(raw) {
        "software\n" -> "Software adapter selected"
        "format\n" -> "RGBA16Float rendering or blending unsupported"
        "size\n" -> "Texture size limit"
        "panic\n" -> "Preview compositor error"
        "memory\n" -> "Out of memory"
        "validation\n" -> "GPU validation error"
        "device\n" -> "GPU device error"
        "init\n" -> "Preview initialization failed"
        else -> return null
    }
    return "Last FilmCraft CPU preview fallback · $cause"
}

private fun applicationSummary(raw:String,windows:Boolean):String? {
    val parts=raw.trimEnd('\n').split(' ')
    if(parts.size!=(if(windows) 3 else 2)) return null
    val name=if(!windows) "Reef" else when(parts[2]) {
        "x64" -> "Windows · x64 via FEX"
        "x86" -> "Windows · x86 via FEX"
        "arm64" -> "Windows · ARM64"
        "msi" -> "Windows · MSI installer"
        "tools" -> "Windows · Wine tools"
        "none" -> "Windows"
        else -> return null
    }
    if (!windows && parts[1]=="none") {
        when(parts[0]) {
            "framework" -> return "Reef · Required macOS framework unavailable"
            "darling-tested" -> return "Darling · ARM64 launch and shutdown passed"
            "darling-test-failed" -> return "Darling · ARM64 test failed"
            "darling-launching" -> return "Darling · Launch requested"
            "darling-closed" -> return "Darling · Closed"
            "darling-failed" -> return "Darling · Launch failed"
            "importing" -> return "Reef · Importing Mac app"
            "imported" -> return "Reef · Imported into Applications · Choose Open in Reef"
            "existing" -> return "Reef · Already installed · Existing app kept"
            "import-failed" -> return "Reef · Import failed · Check the message in Reef"
        }
    }
    val state=when(parts[0]) {
        "launching" -> "Launch requested"
        "running" -> if(windows) "Wine started" else return null
        "closed" -> "Closed"
        "failed" -> "Launch failed"
        "missing" -> "Runtime missing"
        "unsupported" -> "Unsupported app"
        else -> return null
    }
    val route=when(parts[1]) {
        "adreno" -> " · Zink over Adreno Vulkan requested"
        "xclipse" -> " · Zink over Xclipse Vulkan requested"
        "software" -> " · Software rendering requested"
        "none" -> ""
        else -> return null
    }
    return "$name · $state$route"
}

private fun readGuestReport(file:File):String {
    val fd=Os.open(file.path,O_RDONLY or O_NONBLOCK or O_NOFOLLOW or closeOnExecFlag,0)
    try {
        val stat=Os.fstat(fd)
        require(S_ISREG(stat.st_mode) && stat.st_size in 1L..512L)
        val bytes=ByteArray(stat.st_size.toInt())
        var count=0
        while(count<bytes.size) {
            val n=Os.read(fd,bytes,count,bytes.size-count)
            require(n>0)
            count+=n
        }
        return String(bytes,Charsets.US_ASCII)
    } finally { Os.close(fd) }
}

internal class DesktopMedia(context:Context,private val dir:File,val audioEnabled:Boolean,private val gpu:Boolean,val gpuPath:String?,
                            profile:DesktopProfile?=null,environment:DesktopEnvironment=DesktopEnvironment.LXQT,
                            val nativeCutefish:Boolean=false,private val zink:Boolean=true) {
    val desktopLabel=profile?.let { "${it.label} · ${environment.label} · "+if(it.musl) "musl" else "glibc" }
    val browserReports=profile==DesktopProfile.DEBIAN && environment==DesktopEnvironment.CUTEFISH
    private val manager=context.getSystemService(AudioManager::class.java)
    var preferredOutput by mutableStateOf<AudioDeviceInfo?>(null)
    var routeMessage by mutableStateOf<String?>(null)
        private set
    fun outputs()=runCatching {
        manager.getDevices(AudioManager.GET_DEVICES_OUTPUTS).filter { it.isSink }
    }.getOrDefault(emptyList())
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.IO)
    var runtime by mutableStateOf<String?>(null)
        private set
    var graphics by mutableStateOf<GraphicsReport?>(null)
        private set
    var wayland by mutableStateOf<WaylandReport?>(null)
        private set
    var vulkan by mutableStateOf<GraphicsReport?>(null)
        private set
    var cutefish by mutableStateOf<CutefishReport?>(null)
        private set
    private var clientProbes by mutableStateOf<String?>(null)
    private val requests=MediaRequests(dir)
    private var gearsCopyAvailable=false
    @Volatile private var gearsMetrics:String?=null
    @Volatile private var cubeMetrics:String?=null
    var cubeComparison by mutableStateOf<String?>(null)
        private set
    var activeCubeMode by mutableStateOf<CubeMode?>(null)
        private set
    @Volatile private var playback:PlaybackCheck?=null
    @Volatile private var pcm:LocalSocket?=null
    var cubeReady by mutableStateOf(false)
        private set
    var gearsReady by mutableStateOf(false)
        private set
    var activeDemo by mutableStateOf<MediaAction?>(null)
        private set
    var gearsStatus by mutableStateOf<String?>(null)
        private set
    var demoReady by mutableStateOf(false)
        private set
    var demoRunning by mutableStateOf(false)
        private set
    var demoStatus by mutableStateOf<String?>(null)
        private set
    var audioState by mutableStateOf(if(audioEnabled) "Waiting for PulseAudio" else "Disabled")
        private set
    var muted by mutableStateOf(false)
    var ready by mutableStateOf(false)
        private set
    var testing by mutableStateOf(false)
        private set
    var soundStatus by mutableStateOf<String?>(null)
        private set

    fun probeLabel(label:String)=if(nativeCutefish) "Outer labwc · $label" else label

    fun shellSummary(requestedHz:Int?):String=buildString {
        val shell=cutefish
        append("Nested Wayland · ")
        append(shell?.detail ?: "Renderer pending")
        shell?.startupHz?.let { append(" · $it Hz startup") }
        requestedHz?.let { append(" · $it Hz requested") }
        clientProbes?.let { append("\nApp graphics check · $it") }
    }

    suspend fun readCutefishStats():CutefishStats? {
        if(!nativeCutefish) return null
        return withContext(Dispatchers.IO) {
            runCatching { cutefishStats(readGuestReport(File(dir,"cutefish.stats"))) }.getOrNull()
        }
    }

    suspend fun readApplicationReports():List<String> {
        if(!browserReports) return emptyList()
        return withContext(Dispatchers.IO) {
            listOfNotNull(
                runCatching { artcraftSummary(readGuestReport(File(dir,"artcraft.status"))) }.getOrNull(),
                runCatching { filmcraftFallback(readGuestReport(File(dir,"filmcraft.status"))) }.getOrNull(),
                runCatching { reefSummary(readGuestReport(File(dir,"reef.status"))) }.getOrNull(),
                runCatching { windowsSummary(readGuestReport(File(dir,"windows.status"))) }.getOrNull()
            )
        }
    }

    suspend fun readBrowserReport():BrowserReport? {
        if(!browserReports) return null
        return withContext(Dispatchers.IO) {
            runCatching { BrowserReport.parse(readGuestReport(File(dir,"browser.status"))) }.getOrNull()
        }
    }

    // Only app-defined labels. Never copy guest strings, logs, device names or user paths.
    fun testSummary(size:DesktopSize,version:String,requestedHz:Int?=null,stats:CutefishStats?=null,
                    capturePath:WaylandCapturePath?=null,browser:BrowserReport?=null):String=buildString {
        appendLine("Luminux $version · Android API ${android.os.Build.VERSION.SDK_INT}")
        appendLine("${runtime ?: "Runtime pending"} · ${size.geometry}")
        desktopLabel?.let { appendLine(it) }
        if(nativeCutefish) {
            appendLine("Cutefish shell · ${shellSummary(requestedHz)}")
            stats?.let { appendLine(it.summary()) }
            appendLine("Cube and gears · Unavailable in the nested shell")
            appendLine("Display statistics · ${capturePath.cutefishSource()}")
        }
        if(browserReports && browser!=null) appendLine("Last browser launch · ${browser.name} · ${browser.detail}")
        gpuPath?.let { appendLine("Graphics · $it") }
        fun report(label:String,value:GraphicsReport?) {
            appendLine("${probeLabel(label)} · "+(value?.let { it.verdict+" · "+it.detail } ?: "Pending"))
        }
        val wl=wayland
        if(wl!=null) {
            appendLine("${probeLabel("Compositor")} · ${wl.compositor}")
            appendLine("Vulkan startup probe · ${wl.api} · ${wl.buffers}")
        }
        report(if(wl!=null) "${wl.api} Vulkan" else "Linux Vulkan",vulkan)
        report(if(wl!=null) "Xwayland OpenGL" else "Linux OpenGL",graphics)
        if(!nativeCutefish) {
            appendLine("Cube · ${demoStatus ?: "Not run"}")
            cubeMetrics?.let { appendLine(it) }
            cubeComparison?.let { appendLine(it) }
            appendLine("Gears · ${gearsStatus ?: "Not run"}")
            gearsMetrics?.let { appendLine(it) }
        }
        appendLine("Audio · $audioState")
        routeMessage?.let { appendLine("Output · $it") }
        if(audioEnabled) append("Sound · ${soundStatus ?: "Not run"}")
    }.trimEnd()

    fun playDemo(link:DesktopLink,action:MediaAction,compare:Boolean=false) {
        if(!demoReady || !link.ready) return
        if(compare && (action!=MediaAction.CUBE || !link.wayland || wayland?.gpuCompositor!=true)) return
        val gears=action==MediaAction.GEARS
        if(action==MediaAction.SOUND || (if(gears) !gearsReady else !cubeReady)) return
        val tool=if(gears) "glxgears" else "vkcube"
        val api=if(gears) "OpenGL" else "Vulkan"
        fun status(value:String) {
            if(gears) gearsStatus=value else demoStatus=value
        }
        demoReady=false
        activeDemo=action
        if(gears) gearsMetrics=null else {
            cubeMetrics=null
            // A single cube run must not erase the separate pacing report.
            if(compare) cubeComparison=null
        }
        status("Starting $api test…")
        scope.launch {
            suspend fun attempt(copy:Boolean=false,mode:CubeMode?=null):DemoOutcome {
                val motion=DesktopMotion()
                var watch:Job?=null
                val prefix=when {
                    copy -> "Xwayland copy. "
                    mode!=null -> "${mode.label} requested. "
                    else -> ""
                }
                fun onStarted() {
                    status("${prefix}Linux started $tool. Checking for desktop motion…")
                    link.beginDemoMetrics()
                    link.demoMotion=motion
                    watch=launch {
                        while(!motion.moving) delay(50)
                        status("${prefix}Desktop motion detected during the $api test.")
                        demoRunning=true
                    }
                }
                var metrics:String?=null
                val result=try {
                    when {
                        copy -> requests.copyGears(::onStarted)
                        mode!=null -> requests.timedCube(mode,::onStarted)
                        else -> requests.submit(action,onStarted=::onStarted)
                    }
                } finally {
                    link.demoMotion=null
                    metrics=link.endDemoMetrics()
                    watch?.cancelAndJoin()
                }
                return DemoOutcome(result,motion,metrics)
            }
            try {
                if(compare) {
                    val rows=mutableListOf<String>()
                    for(mode in CubeMode.entries) {
                        demoRunning=false
                        activeCubeMode=mode
                        status("Starting native Wayland cube · ${mode.label} requested…")
                        val outcome=attempt(mode=mode)
                        val backend=requests.cubeAttempts?.describe(true).orEmpty()
                        rows+="Cube · ${mode.label} requested · "+listOfNotNull(
                            backend.takeIf { it.isNotEmpty() },outcome.describe(api,tool,link.ready),
                            outcome.metrics
                        ).joinToString(" · ")
                        cubeComparison=rows.joinToString("\n")
                        if(!link.ready || outcome.result !in listOf(MediaResult.COMPLETE,MediaResult.FAILED)) break
                    }
                    status(if(rows.size==CubeMode.entries.size) "Cube pacing results" else "Cube comparison interrupted")
                    return@launch
                }
                val preferCopy=gears && gearsCopyAvailable
                val first=attempt(copy=preferCopy)
                val message=first.describe(api,tool,link.ready)
                if(first.retryGears(preferCopy,link.ready)) {
                    val initial=listOfNotNull("Gears Xwayland copy · $message",first.metrics?.let { "Gears Xwayland copy · $it" })
                    gearsMetrics=initial.joinToString("\n")
                    status("Retrying OpenGL with default Xwayland presentation…")
                    val retry=attempt()
                    gearsMetrics=(initial+listOfNotNull(retry.metrics?.let { "Gears default retry · $it" })).joinToString("\n")
                    status("Default Xwayland retry. "+retry.describe(api,tool,link.ready))
                } else if(gears) {
                    val path=if(preferCopy) "Xwayland copy · " else ""
                    gearsMetrics=first.metrics?.let { if(preferCopy) "Gears Xwayland copy · $it" else "Gears · $it" }
                    status(path+message)
                } else {
                    cubeMetrics=first.metrics?.let { "Cube · $it" }
                    val backend=requests.cubeAttempts?.describe(wayland!=null).orEmpty()
                    status(if(backend.isEmpty()) message else "$backend. $message")
                }
            } finally {
                demoRunning=false
                activeCubeMode=null
                activeDemo=null
                demoReady=true
            }
        }
    }

    fun playTest() {
        if(!ready || muted || testing) return
        testing=true
        soundStatus="Requesting sound from Linux…"
        scope.launch {
            val check=PlaybackCheck()
            playback=check
            try {
                val result=requests.submit(MediaAction.SOUND) { soundStatus="Linux is playing the test sound…" }
                val error=result.problem("paplay")
                if(error==null) withTimeoutOrNull(3000) {
                    while(check.playedOn==null && ready && !muted) delay(50)
                }
                soundStatus=check.result(error,muted,manager.getStreamVolume(AudioManager.STREAM_MUSIC))
            } finally {
                playback=null
                testing=false
            }
        }
    }

    private val attributes=AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build()

    internal fun applyGraphicsReport(raw:String,cubeAvailable:Boolean) {
        runtime=runtimeReport(raw)
        wayland=waylandReport(raw,gpu)
        graphics=graphicsReport(raw,gpu)
        vulkan=vulkanReport(raw,gpu)
        // These demos target the outer session, behind Cutefish's fullscreen surface.
        cubeReady=!nativeCutefish && cubeAvailable
        gearsReady=!nativeCutefish && raw.lineSequence().elementAtOrNull(6)=="gears"
        gearsCopyAvailable=graphics?.hardware==true && wayland?.gpuCompositor==true &&
            raw.lineSequence().firstOrNull()=="zink" &&
            raw.lineSequence().elementAtOrNull(10)=="gears-xcb-copy"
        demoReady=cubeReady || gearsReady
    }

    internal fun applyShellReport(raw:String) {
        if(nativeCutefish) cutefish=cutefishReport(raw,gpu && zink,wayland!=null && vulkan?.hardware==true)
    }

    fun start() {
        scope.launch {
            try {
                val report=File(dir,"graphics")
                withTimeout(90000) { while(!report.exists()) delay(200) }
                val raw=readGuestReport(report)
                applyGraphicsReport(raw,raw.lineSequence().elementAtOrNull(4)?.isNotBlank()==true)
            } catch(e:Exception) {
                if(isActive) { graphics=graphicsReport("",gpu);vulkan=vulkanReport("",gpu) }
            }
            if(nativeCutefish && isActive) {
                val status=File(dir,"cutefish.status")
                while(isActive && !status.exists()) delay(500)
                if(isActive) {
                    applyShellReport(runCatching { readGuestReport(status) }.getOrDefault(""))
                    clientProbes=cutefishClientSummary(
                        runCatching { readGuestReport(File(dir,"clients.status")) }.getOrDefault(""),
                        runCatching { readGuestReport(File(dir,"clients.vk")) }.getOrDefault(""))
                }
            }
        }
        if(audioEnabled) scope.launch {
            try {
                val file=File(dir,"audio.pcm")
                val graphics=File(dir,"graphics")
                withTimeout(90000) { while(!graphics.exists()) delay(200) }
                withTimeout(15000) {
                    while(isActive) {
                        if(File(dir,"audio-disabled").exists()) {
                            audioState="PulseAudio missing. Run desktop setup to update the desktop."
                            return@withTimeout
                        }
                        if(file.exists()) {
                            val socket=LocalSocket()
                            try {
                                socket.connect(LocalSocketAddress(file.path,LocalSocketAddress.Namespace.FILESYSTEM))
                                pcm=socket
                                break
                            } catch(_:java.io.IOException) { socket.close() }
                        }
                        delay(200)
                    }
                }
                val socket=pcm ?: return@launch
                ready=true
                stream(socket.inputStream)
            } catch(_:TimeoutCancellationException) {
                audioState="PulseAudio did not start. Check Log or rerun desktop setup."
            } catch(e:Exception) {
                if(isActive) audioState="Audio unavailable (${e.javaClass.simpleName}). Restart the desktop."
            } finally {
                ready=false
                runCatching { pcm?.close() }
                pcm=null
            }
        }
    }

    fun stop() {
        scope.cancel()
        runCatching { pcm?.shutdownInput() }
        runCatching { pcm?.close() }
    }

    private fun newTrack():AudioTrack {
        val min=AudioTrack.getMinBufferSize(48000,AudioFormat.CHANNEL_OUT_STEREO,AudioFormat.ENCODING_PCM_16BIT)
        check(min>0)
        return AudioTrack.Builder().setAudioAttributes(attributes)
            .setAudioFormat(AudioFormat.Builder().setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                .setSampleRate(48000).setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
            .setTransferMode(AudioTrack.MODE_STREAM).setBufferSizeInBytes(maxOf(min,7680)).build()
    }

    private suspend fun stream(input:InputStream) {
        // Consume in 10 ms blocks. Drain the socket even when muted
        // so unmuting cannot replay stale audio or stall the guest sound server.
        val buffer=ByteArray(1920)
        var count=0
        var track:AudioTrack?=null
        var appliedId:Int?=null
        var accepted=true
        var route=PlaybackRoute()
        var nextObservation=0L
        var retryAfter=0L
        val devices=object:AudioDeviceCallback() {
            override fun onAudioDevicesRemoved(removedDevices:Array<out AudioDeviceInfo>) {
                val preferred=preferredOutput ?: return
                if(removedDevices.any { it.id==preferred.id }) preferredOutput=null
            }
        }
        fun applyRoute(output:AudioTrack) {
            val target=preferredOutput
            if(appliedId==target?.id) return
            accepted=runCatching { output.setPreferredDevice(target) }.getOrDefault(false)
            if(!accepted) runCatching { output.setPreferredDevice(null) }
            appliedId=target?.id
            route=PlaybackRoute()
            nextObservation=0
        }
        var lastSound=0L
        var writtenFrames=0L
        var focus:AudioFocusRequest?=null
        val focused=java.util.concurrent.atomic.AtomicBoolean(false)
        fun release() {
            playback?.released()
            writtenFrames=0L
            track?.release()
            track=null
            appliedId=null
            accepted=true
            routeMessage=null
            route=PlaybackRoute()
            nextObservation=0
            focus?.let { manager.abandonAudioFocusRequest(it) }
            focus=null
            focused.set(false)
        }
        audioState="Ready · 48 kHz stereo"
        manager.registerAudioDeviceCallback(devices,null)
        try {
            while(currentCoroutineContext().isActive) {
                if(track!=null && (muted || !focused.get() || SystemClock.elapsedRealtime()-lastSound>1500)) {
                    release()
                    audioState="Ready · 48 kHz stereo"
                }
                val n=input.read(buffer,count,buffer.size-count)
                if(n<0) { audioState="PulseAudio disconnected"; return }
                count+=n
                if(count<buffer.size) continue
                count=0
                val audible=buffer.any { it.toInt()!=0 }
                val test=playback
                if(audible) test?.received=true
                if(audible && !muted) {
                    lastSound=SystemClock.elapsedRealtime()
                    if(track==null && lastSound>=retryAfter) {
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
                            val created=newTrack()
                            track=created
                            // Send the preference before the first frame, also
                            // when resuming from silence or a USB disconnect.
                            applyRoute(created)
                            created.play()
                            audioState="Playing · 48 kHz stereo"
                        }
                    }
                }
                val output=track
                if(output!=null && !muted) {
                    applyRoute(output)
                    var sent=0
                    var stalledAt=0L
                    while(sent<buffer.size && currentCoroutineContext().isActive && !muted) {
                        val wrote=output.write(buffer,sent,buffer.size-sent,AudioTrack.WRITE_NON_BLOCKING)
                        if(wrote>0) {
                            sent+=wrote
                            stalledAt=0
                            continue
                        }
                        val now=SystemClock.elapsedRealtime()
                        if(stalledAt==0L) stalledAt=now
                        if(wrote==AudioTrack.ERROR_DEAD_OBJECT || (wrote==0 && now-stalledAt>=500)) {
                            // A removed output can invalidate the track. Keep
                            // draining the guest and reopen on fresh PCM.
                            release()
                            retryAfter=now+150
                            audioState="Reconnecting Android audio"
                            break
                        }
                        check(wrote==0)
                        delay(3)
                    }
                    if(track==null) continue
                    val now=SystemClock.elapsedRealtime()
                    if(now>=nextObservation) {
                        val device=runCatching { output.routedDevice }.getOrNull()
                        routeMessage=route.observe(appliedId,accepted,device?.id,device?.type,output.playbackHeadPosition)
                        nextObservation=now+250
                    }
                    writtenFrames+=sent/4
                    if(test!=null) {
                        if(audible && sent==buffer.size) test.written(writtenFrames)
                        test.observe(output.playbackHeadPosition) {
                            outputLabel(runCatching { output.routedDevice?.type }.getOrNull())
                        }
                    }
                }
            }
        } finally {
            manager.unregisterAudioDeviceCallback(devices)
            release()
        }
    }
}
