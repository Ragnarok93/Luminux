package app.luminux.android

import android.content.Context
import android.graphics.*
import android.net.LocalSocket
import android.net.LocalSocketAddress
import android.view.*
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import androidx.compose.runtime.*
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.conflate
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.io.*
import kotlin.math.abs

/** Only a private filesystem socket is accepted. There is no host/port option. */
internal class FrameReader(private val input:DataInputStream,private val output:DataOutputStream,
                           private val size:DesktopSize=Resolution.HD.standard):DesktopFrames {
    override var cursor:GuestCursor?=null
        private set
    override var pixelUpdate=false
        private set
    override var hasFrame=false
        private set
    var requestNs=0L
        private set
    var firstByteNs=0L
        private set
    override fun handshake() {
        val banner=ByteArray(12)
        input.readFully(banner)
        require(String(banner,Charsets.US_ASCII)=="RFB 003.008\n")
        output.write(banner)
        val methods=ByteArray(input.readUnsignedByte())
        input.readFully(methods)
        require(1.toByte() in methods)
        output.writeByte(1)
        require(input.readInt()==0)
        output.writeByte(1)
        require(input.readUnsignedShort()==size.width && input.readUnsignedShort()==size.height)
        input.readFully(ByteArray(16))
        val n=input.readInt()
        require(n in 0..16384)
        input.readFully(ByteArray(n))
        output.write(byteArrayOf(0,0,0,0,32,24,0,1,0,-1,0,-1,0,-1,16,8,0,0,0,0))
        // RFC 6143 section 7.8.1. Keep Raw as the only framebuffer encoding.
        output.write(byteArrayOf(2,0,0,2,0,0,0,0))
        output.writeInt(-239)
    }
    override fun request(incremental:Boolean) = synchronized(output) {
        // A cursor-only reply can arrive before TigerVNC sends any pixels.
        // Incremental updates need a base frame to draw on.
        requestNs=System.nanoTime()
        output.write(byteArrayOf(3,if(incremental && hasFrame) 1 else 0,0,0,0,0,
            (size.width shr 8).toByte(),size.width.toByte(),(size.height shr 8).toByte(),size.height.toByte()))
    }
    // Read whole scanlines in bounded stripes, even when Xvnc sends one
    // full-screen rectangle. Never pass an entire frame array to LocalSocket.
    private val bytes=ByteArray(128*1024)
    private val words=ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asIntBuffer()
    var measurePayload=false
    var payloadBytes=0
        private set
    var rectangles=0
        private set
    var payloadReadNs=0L
        private set
    var unpackNs=0L
        private set
    override var left=0
        private set
    override var top=0
        private set
    override var right=0
        private set
    override var bottom=0
        private set
    override fun receive(pixels:IntArray)=readUpdate(pixels,null)
    fun receive(stage:X11Pixels)=readUpdate(null,stage)

    private fun readUpdate(pixels:IntArray?,stage:X11Pixels?):Boolean {
        pixelUpdate=false
        payloadBytes=0;rectangles=0;payloadReadNs=0;unpackNs=0
        left=size.width;top=size.height;right=0;bottom=0
        val type=input.readUnsignedByte()
        firstByteNs=System.nanoTime()
        when(type) {
            2 -> return false
            0 -> input.readUnsignedByte()
            else -> error("Unexpected display message")
        }
        val count=input.readUnsignedShort()
        require(count<=4096)
        var remaining=size.width*size.height*2
        repeat(count) {
            val x=input.readUnsignedShort()
            val y=input.readUnsignedShort()
            val w=input.readUnsignedShort()
            val h=input.readUnsignedShort()
            val encoding=input.readInt()
            if(encoding==-239) {
                require(w<=256 && h<=256 && w*h<=remaining)
                remaining-=w*h
                cursor=if(w==0 || h==0) null else {
                    require(x<w && y<h)
                    val image=ByteArray(w*h*4).also { input.readFully(it) }
                    val mask=ByteArray(((w+7)/8)*h).also { input.readFully(it) }
                    GuestCursor(w,h,x,y,image,mask)
                }
                return@repeat
            }
            require(encoding==0 && w+x<=size.width && h+y<=size.height && w*h<=remaining)
            remaining-=w*h
            if(w==0 || h==0) return@repeat
            if(!pixelUpdate) stage?.beginUpdate()
            if(!hasFrame && (w!=size.width || h!=size.height)) pixels?.fill(0xff000000.toInt())
            pixelUpdate=true
            rectangles++
            payloadBytes+=w*h*4
            left=minOf(left,x);top=minOf(top,y)
            right=maxOf(right,x+w);bottom=maxOf(bottom,y+h)
            val stripeRows=bytes.size/(w*4)
            var row=0
            while(row<h) {
                val rows=minOf(stripeRows,h-row)
                val before=if(measurePayload) System.nanoTime() else 0L
                input.readFully(bytes,0,w*rows*4)
                val read=if(measurePayload) System.nanoTime() else 0L
                if(stage!=null) stage.put(bytes,x,y+row,w,rows)
                else unpackBitmap(checkNotNull(pixels),x,y+row,w,rows)
                if(measurePayload) {
                    payloadReadNs+=read-before
                    unpackNs+=System.nanoTime()-read
                }
                row+=rows
            }
            hasFrame=true
        }
        return true
    }

    private fun unpackBitmap(pixels:IntArray,x:Int,y:Int,w:Int,h:Int) {
        words.rewind()
        val length=if(w==size.width) w*h else w
        val spans=if(w==size.width) 1 else h
        repeat(spans) { row ->
            val start=(row+y)*size.width+x
            words.get(pixels,start,length)
            for(i in start until start+length) pixels[i]=pixels[i] or 0xff000000.toInt()
        }
    }
}

// A first X11 update after hardware fallback can be a small rectangle.
// Restore the complete decoder image before accepting partial updates.
internal fun updateBitmap(current:Bitmap?,pixels:IntArray,size:DesktopSize,reader:DesktopFrames):Bitmap {
    if(current==null || !current.isMutable) {
        val bitmap=Bitmap.createBitmap(size.width,size.height,Bitmap.Config.ARGB_8888)
        bitmap.setPixels(pixels,0,size.width,0,0,size.width,size.height)
        return bitmap
    }
    val x=reader.left
    val y=reader.top
    current.setPixels(pixels,y*size.width+x,size.width,x,y,reader.right-x,reader.bottom-y)
    return current
}

// Measure delivery to the phone, including transfer and main thread delay.
internal class DesktopRate {
    private val times=LongArray(512)
    private var next=0
    private var count=0
    private var targetHz=0
    private val cadence=UpdateCadence()
    fun pacing()=cadence.summary()

    @Synchronized fun record(now:Long,target:Int=60) {
        cadence.record(now,target)
        if(targetHz!=target) {
            targetHz=target
            count=0
            next=0
        }
        times[next]=now
        next=(next+1)%times.size
        count=minOf(count+1,times.size)
    }

    @Synchronized fun label(now:Long):String {
        if(count==0) return "Waiting for frames"
        val last=times[(next+times.size-1)%times.size]
        if(now-last>=1_000_000_000L) return "0 FPS · Idle"
        if(now-last>100_000_000L) return "Sparse updates"
        var intervals=0
        var span=0L
        for(i in 1 until count) {
            val delta=last-times[(next+times.size-1-i)%times.size]
            // A clock or blinking cursor can produce a new update about
            // once per second. Don't bridge that gap to the previous burst.
            if(delta>1_000_000_000L || delta-span>100_000_000L) break
            intervals=i
            span=delta
        }
        if(span<=0) return if(count>1) "Sparse updates" else "Sampling…"
        val ms=span/1_000_000.0/intervals
        return String.format(java.util.Locale.ROOT,"%.1f FPS · %.1f ms",1000.0/ms,ms)
    }
}

class DesktopLink(private val file:File,size:DesktopSize,val driver:String=CANVAS,
                  private val launchRate:Int=60,val wayland:Boolean=false,private val direct:Boolean=false,
                  private val nativeCutefish:Boolean=false) {
    var size by mutableStateOf(size)
        private set
    internal var mainRates by mutableStateOf<OutputRates?>(null)
    internal var externalRates by mutableStateOf<OutputRates?>(null)
    internal var fpsLimit by mutableIntStateOf(0)
    internal var phoneHz by mutableIntStateOf(0)
    internal var monitorHz by mutableIntStateOf(0)
    internal fun preferredHz(external:Boolean):Int {
        val requested=if(external) monitorHz else phoneHz
        return requested.takeIf { it>0 } ?: fpsLimit
    }
    internal var serverRate by mutableIntStateOf(launchRate)
        private set
    internal var rateError by mutableStateOf(false)
        private set
    internal val targetRate get()=streamTarget(mainRates,externalRates,fpsLimit,phoneHz,monitorHz)
    internal var capturePath by mutableStateOf<WaylandCapturePath?>(null)
        private set
    internal fun noteCapturePath(path:WaylandCapturePath) {
        if(capturePath==path) return
        if(capturePath!=null) {
            // Don't attribute the old path's active intervals and copies to
            // its replacement when labwc takes over without a size change.
            rate=DesktopRate()
            transfer=TransferStats(size.width*size.height)
        }
        capturePath=path
    }
    internal val transport get()=if(!wayland) "X11 · Xvnc" else when(val path=capturePath) {
        null -> "Wayland · Waiting for capture"
        WaylandCapturePath.CUTEFISH_DIRECT -> "Wayland · ${path.label} · Pipelined"
        else -> {
            val capture=if(nativeCutefish && path==WaylandCapturePath.WLR_FALLBACK)
                "wlr screencopy · Shared memory · Cutefish fallback" else path.label
            "Wayland · labwc · $capture · Pipelined"
        }
    }
    internal fun rateSummary(includeSelection:Boolean=false)=listOfNotNull(
        transport,
        if(includeSelection || (wayland && driver==CANVAS) || (!wayland && driver!=CANVAS)) when(driver) {
            CANVAS -> presentation
            else -> "Android display · "+(if(driver==SYSTEM) "System" else "Custom")+" Vulkan selected · "+when {
                hardware!=null -> "Hardware buffers"
                !ready -> "Waiting for frames"
                useHardwareFrames(android.os.Build.VERSION.SDK_INT,wayland,driver,direct) ->
                    "Bitmap fallback"+(fallbackReason?.let { " · $it" } ?: "")
                !wayland && android.os.Build.VERSION.SDK_INT<33 -> "Bitmap · Direct presentation needs Android 13"
                !wayland && !direct -> "Bitmap · Direct presentation off"
                else -> "Bitmap"
            }
        } else null,
        if(android.os.Build.VERSION.SDK_INT>=33) hardware?.takeIf { it.submitted>0 }?.let { "SurfaceControl · ${it.submitted} frame submissions" } else null,
        if(android.os.Build.VERSION.SDK_INT>=33) hardware?.committed?.describe("Android") else null,
        "Desktop updates now · "+rate.label(System.nanoTime()),
        rate.pacing(),
        if(mainRates!=null) phoneDelivery.describe("Phone") else null,
        if(externalRates!=null) monitorDelivery.describe("Monitor") else null,
        if(wayland) "Workspace · "+scaledWorkspace(size,controls.scale)+" · "+controls.scale+"%" else null,
        if(wayland || hardware!=null) transfer.summary() else null,
        mainRates?.describe("Main",preferredHz(false)),externalRates?.describe("Monitor",preferredHz(true)),
        "Desktop target · $targetRate FPS · "+if(rateError) "Server change unconfirmed" else "Server $serverRate FPS"
    ).joinToString("\n")

    private suspend fun followDisplays() {
        val control=MediaRequests(checkNotNull(file.parentFile))
        snapshotFlow {
            if(mainRates==null && externalRates==null) null else targetRate
        }.conflate().collect { target ->
            if(target==null || (target==serverRate && !rateError)) return@collect
            val result=control.refresh(target)
            rateError=result!=MediaResult.COMPLETE
            if(!rateError) serverRate=target
        }
    }

    var presentation by mutableStateOf(if(driver==CANVAS) "Android default" else "Waiting for display…")
    private var fallbackReason by mutableStateOf<String?>(null)
    var monitor by mutableStateOf<String?>(null)
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.IO)
    internal val controls=DesktopControls(checkNotNull(file.parentFile),scope)
    internal val phoneDelivery=PresentationStats()
    internal val monitorDelivery=PresentationStats()
    internal val frameWakeups by lazy {
        val main=androidx.core.os.HandlerCompat.createAsync(android.os.Looper.getMainLooper())
        FrameWakeups { main.post(it) }
    }
    @Volatile private var demoMetrics:DemoMetrics?=null
    internal fun beginDemoMetrics() {
        demoMetrics=DemoMetrics(System.nanoTime(),size,targetRate,phoneDelivery,monitorDelivery)
    }
    internal fun endDemoMetrics():String? {
        val window=demoMetrics ?: return null
        demoMetrics=null
        return window.summary(System.nanoTime())
    }
    internal val textTap=if(nativeCutefish && wayland) DesktopTextTap() else null
    private val events=Channel<ByteArray>(256)
    private val socket=LocalSocket()
    internal var cursor by mutableStateOf<GuestCursor?>(null)
        private set
    internal var cursorImage:Bitmap?=null
        private set
    internal fun updateCursor(shape:GuestCursor?) {
        cursorImage=shape?.let { Bitmap.createBitmap(it.pixels,it.width,it.height,Bitmap.Config.ARGB_8888) }
        cursor=shape
    }
    internal var pointerX=0
        private set
    internal var pointerY=0
        private set
    internal var motion by mutableIntStateOf(0)
        private set
    var message by mutableStateOf(if(wayland) "Waiting for Wayland…" else "Waiting for the X server…")
    var frame by mutableStateOf<Bitmap?>(null)
    internal var hardware by mutableStateOf<HardwareFrames?>(null)
        private set
    internal val ready get()=hardware!=null || frame!=null
    @Volatile internal var transfer=TransferStats(size.width*size.height)
        private set
    internal fun layerFailed(source:HardwareFrames,last:Bitmap?) {
        if(hardware!==source) return
        hardware=null
        frame=last
        fallbackReason="Display layer unavailable"
        presentation="Display layer unavailable · Using bitmap"
        revision++
    }
    @Volatile internal var demoMotion:DesktopMotion?=null
    @Volatile internal var rate=DesktopRate()
        private set
    internal var showRate by mutableStateOf(false)
    var revision by mutableIntStateOf(0)
    fun start() {
        scope.launch {
            var presenter:HardwareFrames?=null
            try {
                // A failed GPU probe can restart Xvnc. Wait for the final server.
                val ready=File(file.parentFile,"graphics")
                withTimeout(90000) { while (!ready.exists() || !file.exists()) delay(250) }
                socket.connect(LocalSocketAddress(file.path, LocalSocketAddress.Namespace.FILESYSTEM))
                val output=DataOutputStream(socket.outputStream)
                val reader:DesktopFrames=if(wayland) {
                    if(android.os.Build.VERSION.SDK_INT>=30) {
                        WaylandFrames(socket,DataInputStream(socket.inputStream),output,size)
                    } else error("Wayland requires Android 11 or later.")
                } else FrameReader(DataInputStream(BufferedInputStream(socket.inputStream,65536)),output,size)
                reader.handshake()
                var pixels:IntArray?=null
                var x11Pixels:X11Pixels?=null
                fun backing()=pixels ?: IntArray(size.width*size.height).also { pixels=it }
                fun configurePresenter() {
                    fallbackReason=null
                    if(android.os.Build.VERSION.SDK_INT>=33 &&
                        useHardwareFrames(android.os.Build.VERSION.SDK_INT,wayland,driver,direct)) {
                        try {
                            if(!wayland) x11Pixels=X11Pixels(size)
                            presenter=HardwareFrames(size,driver!=CANVAS)
                        }
                        catch(_:OutOfMemoryError) { fallbackReason="Insufficient buffer memory" }
                        catch(_:Exception) { fallbackReason="Hardware buffers unsupported" }
                        catch(_:LinkageError) { fallbackReason="Native presenter unavailable" }
                        if(presenter==null) {
                            x11Pixels=null
                            presentation="$fallbackReason · Using bitmap"
                        }
                    } else if(wayland && driver==CANVAS) presentation="Android default · Bitmap"
                }
                configurePresenter()
                launch {
                    try { for(event in events) synchronized(output) { output.write(event) } }
                    catch (_:IOException) { socket.close() }
                }
                launch { followDisplays() }
                val clock=RequestClock()
                reader.request(false)
                while(isActive) {
                    val decodedNs:Long
                    val startNs:Long
                    var setupUs=0
                    var captureUs=0
                    var rearmUs=0
                    var commitToReadyUs=-1
                    var directFrame=false
                    var copied=size.width*size.height
                    if(android.os.Build.VERSION.SDK_INT>=30 && reader is WaylandFrames) {
                        reader.awaitFrame()
                        setupUs=reader.setupUs
                        captureUs=reader.captureUs
                        rearmUs=reader.rearmUs
                        commitToReadyUs=reader.commitToReadyUs
                        noteCapturePath(reader.path)
                        if(reader.size!=size) {
                            val old=presenter
                            presenter=null
                            pixels=null
                            withContext(Dispatchers.Main) {
                                hardware=null
                                frame=null
                                size=reader.size
                                transfer=TransferStats(size.width*size.height)
                                revision++
                            }
                            if(android.os.Build.VERSION.SDK_INT>=33) old?.close()
                            configurePresenter()
                            copied=size.width*size.height
                        }
                        decodedNs=System.nanoTime()
                        startNs=decodedNs
                        demoMotion?.observe(reader.words,size.width)
                    } else {
                        val stage=x11Pixels
                        if(reader is FrameReader) reader.measurePayload=demoMetrics!=null
                        if(reader is FrameReader && stage!=null) {
                            if(!reader.receive(stage)) continue
                        } else if(!reader.receive(backing())) continue
                        // Spend this interval on guest rendering, socket delivery
                        // and decode first. Hold only the remaining time, if any.
                        decodedNs=System.nanoTime()
                        val waitNs=clock.x11WaitNanos(decodedNs,targetRate,reader.pixelUpdate)
                        startNs=if(waitNs>0) awaitX11Deadline(decodedNs+waitNs) else decodedNs
                        if(reader.pixelUpdate) {
                            if(stage!=null) demoMotion?.observe(stage.words,size.width)
                            else demoMotion?.observe(backing(),size.width)
                        }
                    }
                    // Cursor shape updates may arrive alone or alongside X11
                    // pixels. Keep the overlay separate from buffer generations.
                    if(cursor!==reader.cursor) withContext(Dispatchers.Main) {
                        updateCursor(reader.cursor)
                    }
                    val active=presenter
                    if(android.os.Build.VERSION.SDK_INT>=33 && active!=null && reader.pixelUpdate) {
                        directFrame=if(reader is WaylandFrames) active.publish(reader.mapped,reader.tag,reader.damage)
                        else {
                            val stage=checkNotNull(x11Pixels)
                            active.publish(stage.mapped,64,stage.damage)
                        }
                        if(directFrame) {
                            copied=active.copiedPixels
                            if(hardware!==active && active.failure==null) {
                                hardware=active
                                if(driver==CANVAS) presentation="HardwareBuffer · SurfaceControl"
                                else revision++
                            }
                            if(driver!=CANVAS) frameWakeups.published()
                            rate.record(System.nanoTime(),targetRate)
                        } else {
                            fallbackReason="${active.failure} failed"
                            presentation="$fallbackReason · Using bitmap"
                            active.close()
                            presenter=null
                            // This may be a partial update. Seed the entire bitmap
                            // decoder from the latest complete image before switching.
                            x11Pixels?.decode(backing())
                            x11Pixels=null
                        }
                    }
                    if(reader.pixelUpdate && !directFrame) {
                        if(android.os.Build.VERSION.SDK_INT>=30 && reader is WaylandFrames) reader.decode(backing())
                        withContext(Dispatchers.Main) {
                            frame=updateBitmap(frame,backing(),size,reader)
                            hardware=null
                            rate.record(System.nanoTime(),targetRate)
                            revision++
                        }
                    }
                    val now=System.nanoTime()
                    val transferNs=now-startNs
                    if(wayland || directFrame) transfer.record(transferNs,copied)
                    if(reader.pixelUpdate) demoMetrics?.record(now,size,targetRate,transferNs,setupUs,
                        captureUs,wayland,rearmUs,capturePath,commitToReadyUs,
                        x11=if(reader is FrameReader) X11Timing(reader.requestNs,reader.firstByteNs,decodedNs,
                            reader.payloadBytes,reader.rectangles,reader.payloadReadNs,reader.unpackNs,startNs) else null)
                    if(wayland) {
                        // The compositor can fill its other slot during this wait.
                        val wait=clock.waitMillis(now,targetRate)
                        if(wait>0) delay(wait)
                    }
                    // X11 keeps one request outstanding, with no post-publish
                    // timer. A Bell leaves the original request outstanding.
                    reader.request(true)
                }
            } catch(e:Exception) {
                message=when {
                    nativeCutefish -> "Cutefish disconnected. Check Log or turn off Direct Cutefish frames and start again."
                    wayland -> "Wayland disconnected (${e.javaClass.simpleName}). Check Log or restart with X11."
                    else -> "Display disconnected. Open the session log for details."
                }
                frame=null
            } finally {
                hardware=null
                if(android.os.Build.VERSION.SDK_INT>=33) presenter?.close()
                coroutineContext.cancelChildren()
                events.close()
                runCatching { socket.close() }
            }
        }
    }
    fun stop() {
        scope.cancel()
        hardware=null
        events.close()
        runCatching { socket.close() }
        frame=null
    }
    internal fun type(symbols:IntArray)=events.trySend(keyStrokes(symbols)).isSuccess
    fun pointer(mask:Int,x:Int,y:Int) {
        pointerX=x
        pointerY=y
        motion++
        events.trySend(byteArrayOf(5,mask.toByte(),(x shr 8).toByte(),x.toByte(),(y shr 8).toByte(),y.toByte()))
    }
    fun key(code:Int,down:Boolean) {
        events.trySend(byteArrayOf(4,if(down) 1 else 0,0,0,(code ushr 24).toByte(),
            (code ushr 16).toByte(),(code ushr 8).toByte(),code.toByte()))
    }
}

// Canvas, the Vulkan surface and pointer events share exactly the same bounds.
internal data class Viewport(val left:Int,val top:Int,val width:Int,val height:Int) {
    // A downscaled output must still be able to reach the final guest pixel
    // so edge activation and corner controls work on sub-1080p displays.
    private fun coordinate(value:Float,span:Int,pixels:Int)=when {
        span<=1 || value<=0 -> 0
        value>=span-1 -> pixels-1
        else -> (value*pixels/span).toInt().coerceIn(0,pixels-1)
    }
    fun guestX(x:Float,guest:DesktopSize)=coordinate(x-left,width,guest.width)
    fun guestY(y:Float,guest:DesktopSize)=coordinate(y-top,height,guest.height)
}

internal fun desktopViewport(w:Int,h:Int,size:DesktopSize,fill:Boolean=false):Viewport {
    if(w<=0 || h<=0) return Viewport(0,0,0,0)
    if(fill) return Viewport(0,0,w,h)
    val delta=w.toLong()*size.height-h.toLong()*size.width
    val width=if(delta>0) ((h.toLong()*size.width+size.height/2)/size.height).toInt() else w
    val height=if(delta<0) ((w.toLong()*size.height+size.width/2)/size.width).toInt() else h
    return Viewport((w-width)/2,(h-height)/2,width,height)
}

class GuestScreen(context:Context,private val link:DesktopLink,private val mirror:Boolean=false):android.widget.FrameLayout(context) {
    internal var fillOutput=mirror
        set(value) {
            if(field==value) return
            field=value
            requestLayout()
            invalidate()
        }
    private var presenting=false
    private var driverFailed=false
    private var submit:(()->Unit)?=null
    init {
        setWillNotDraw(false)
        if(link.driver!=CANVAS && android.os.Build.VERSION.SDK_INT>=27) {
            val texture=VulkanView(context,link,mirror,{ active -> presenting=active;invalidate() }) { failed ->
                driverFailed=true
                submit=null
                post {
                    removeView(failed)
                    refresh()
                }
            }
            submit={texture.refresh()}
            addView(texture,LayoutParams(LayoutParams.MATCH_PARENT,LayoutParams.MATCH_PARENT))
        } else if(link.driver!=CANVAS) link.presentation="Android default · Vulkan needs Android 8.1"
    }
    private var directView:SurfaceView?=null
    private var lastCursor:GuestCursor?=null
    fun refresh() {
        val hardware=if(link.driver==CANVAS || driverFailed) link.hardware else null
        if(android.os.Build.VERSION.SDK_INT>=33 && hardware!=null && directView==null) {
            val output=hardware.view(context) { last ->
                post { link.layerFailed(hardware,last) }
            }
            directView=output
            addView(output,LayoutParams(LayoutParams.MATCH_PARENT,LayoutParams.MATCH_PARENT))
            if(mirror) link.monitor="SurfaceControl · Shared hardware buffer"
        } else if(hardware==null && directView!=null) {
            removeView(directView)
            directView=null
            if(mirror) link.monitor=null
        }
        if(android.os.Build.VERSION.SDK_INT>=35) {
            val rates=if(mirror) link.externalRates else link.mainRates
            val hz=rates?.request(link.preferredHz(mirror))
            if(hz!=null && requestedFrameRate!=hz) {
                requestedFrameRate=hz
                getChildAt(0)?.requestedFrameRate=hz
            }
        }
        submit?.invoke()
        if(directView==null && !presenting) invalidate()
        refreshCursor()
    }
    internal fun refreshCursor() {
        if(lastCursor===link.cursor) return
        invalidate()
        // Refresh the resolved pointer for a stationary mouse as an X11
        // cursor arrives or disappears, including cursor-only updates.
        if(!link.wayland && (lastCursor==null)!=(link.cursor==null)) pointerIcon=null
        lastCursor=link.cursor
    }
    override fun onLayout(changed:Boolean,left:Int,top:Int,right:Int,bottom:Int) {
        super.onLayout(changed,left,top,right,bottom)
        val area=desktopViewport(width,height,link.size,fillOutput)
        boundsInView=area
        dest.set(area.left.toFloat(),area.top.toFloat(),(area.left+area.width).toFloat(),(area.top+area.height).toFloat())
        for(i in 0 until childCount) getChildAt(i).layout(area.left,area.top,area.left+area.width,area.top+area.height)
    }
    private val paint=Paint(Paint.FILTER_BITMAP_FLAG)
    private val dest=RectF()
    private var boundsInView=Viewport(0,0,0,0)
    private val hiddenMouse by lazy(LazyThreadSafetyMode.NONE) {
        PointerIcon.getSystemIcon(context,PointerIcon.TYPE_NULL)
    }
    // Capture confines the mouse, whereas this icon controls visibility.
    // Wayland paints the guest pointer into each frame. On X11 draw the
    // negotiated cursor below, keeping Android's until a sprite is available.
    // Resolve on the parent so TextureView/SurfaceView cannot replace it.
    override fun onResolvePointerIcon(event:MotionEvent,pointerIndex:Int):PointerIcon? {
        val tool=event.getToolType(pointerIndex)
        if(tool!=MotionEvent.TOOL_TYPE_STYLUS && tool!=MotionEvent.TOOL_TYPE_ERASER &&
            (tool==MotionEvent.TOOL_TYPE_MOUSE || event.isFromSource(InputDevice.SOURCE_MOUSE) ||
             event.isFromSource(InputDevice.SOURCE_TOUCHPAD)) &&
            link.ready && (link.wayland || link.cursorImage!=null) &&
            dest.contains(event.getX(pointerIndex),event.getY(pointerIndex))) return hiddenMouse
        return super.onResolvePointerIcon(event,pointerIndex)
    }
    init {
        // Render layers are display-only. The parent owns the IME connection.
        descendantFocusability=FOCUS_BLOCK_DESCENDANTS
        isFocusableInTouchMode=true
        isFocusable=true
        contentDescription="Linux desktop"
    }
    override fun onDraw(canvas:Canvas) {
        canvas.drawColor(Color.BLACK)
        if(!presenting) link.frame?.let { canvas.drawBitmap(it,null,dest,paint) }
    }
    override fun dispatchDraw(canvas:Canvas) {
        super.dispatchDraw(canvas)
        val cursor=link.cursor ?: return
        val image=link.cursorImage ?: return
        if(link.motion==0) return
        val checkpoint=canvas.save()
        canvas.clipRect(dest)
        canvas.translate(dest.left,dest.top)
        canvas.scale(dest.width()/link.size.width,dest.height()/link.size.height)
        canvas.drawBitmap(image,(link.pointerX-cursor.hotX).toFloat(),(link.pointerY-cursor.hotY).toFloat(),paint)
        canvas.restoreToCount(checkpoint)
    }
    private var editor:DesktopInput?=null
    override fun onCheckIsTextEditor()=!mirror
    override fun onCreateInputConnection(info:EditorInfo):InputConnection? {
        if(mirror) return null
        editor?.closeConnection()
        return DesktopInput(this,info,link::type).also { editor=it }
    }
    fun showKeyboard() {
        if(mirror || !link.ready) return
        cancelTextTap()
        showSessionKeyboard()
    }
    private val checkCursor=Runnable {
        if(hasWindowFocus() && link.cursor?.text==true) showKeyboard()
    }
    private fun cancelTextTap() {
        if(!mirror) link.textTap?.cancel()
        removeCallbacks(checkCursor)
    }
    override fun onDetachedFromWindow() {
        cancelEdge()
        input.release()
        cancelTextTap()
        editor?.closeConnection()
        editor=null
        super.onDetachedFromWindow()
    }
    private val input=GuestInput(this,link,{boundsInView},::cancelTextTap) {
        if(!mirror && hasWindowFocus()) {
            if(!link.wayland) postDelayed(checkCursor,160)
            else link.textTap?.arm {
                if(isAttachedToWindow && isShown && hasWindowFocus()) showKeyboard()
            }
        }
    }
    override fun onWindowFocusChanged(hasWindowFocus:Boolean) {
        super.onWindowFocusChanged(hasWindowFocus)
        if(hasWindowFocus) input.windowFocused() else {
            cancelEdge()
            cancelTextTap()
            input.release()
        }
    }
    override fun onFocusChanged(gainFocus:Boolean,direction:Int,previouslyFocusedRect:Rect?) {
        super.onFocusChanged(gainFocus,direction,previouslyFocusedRect)
        if(!gainFocus) input.release()
    }
    internal fun releaseMouse()=input.releaseMouse()
    override fun onPointerCaptureChange(hasCapture:Boolean) {
        super.onPointerCaptureChange(hasCapture)
        cancelEdge()
        input.captureChanged(hasCapture)
    }
    override fun onCapturedPointerEvent(event:MotionEvent)=input.captured(event)
    override fun onTouchEvent(e:MotionEvent):Boolean {
        if(e.actionMasked==MotionEvent.ACTION_DOWN) {
            cancelEdge()
            cancelTextTap()
            if(!dest.contains(e.x,e.y)) return false
            editor?.finishComposingText()
        }
        return input.touch(e)
    }
    // Leave the entire DeX workspace clickable. A deliberate hover gives
    // mouse-only users a way to recover the hidden toolbar without Back.
    internal var onTopEdge:(()->Unit)?=null
        set(value) {
            // Ctrl+M or Back revealed DeX controls in the same window.
            if(field!=null && value==null) {
                cancelEdge()
                releaseMouse()
            }
            field=value
        }
    private var waitingAtEdge=false
    private val reveal=Runnable {
        waitingAtEdge=false
        if(hasWindowFocus() && !hasPointerCapture()) onTopEdge?.invoke()
    }
    private fun cancelEdge() {
        if(waitingAtEdge) removeCallbacks(reveal)
        waitingAtEdge=false
    }
    override fun onHoverEvent(event:MotionEvent):Boolean {
        if(onTopEdge==null || event.actionMasked==MotionEvent.ACTION_HOVER_EXIT ||
            event.buttonState!=0 || event.y>2*resources.displayMetrics.density) cancelEdge()
        else if(!waitingAtEdge) waitingAtEdge=postDelayed(reveal,650)
        return input.generic(event)||super.onHoverEvent(event)
    }
    override fun onGenericMotionEvent(event:MotionEvent)=input.generic(event)||super.onGenericMotionEvent(event)
    override fun onKeyDown(keyCode:Int,event:KeyEvent)=input.key(event,true)||super.onKeyDown(keyCode,event)
    override fun onKeyUp(keyCode:Int,event:KeyEvent)=input.key(event,false)||super.onKeyUp(keyCode,event)
}
