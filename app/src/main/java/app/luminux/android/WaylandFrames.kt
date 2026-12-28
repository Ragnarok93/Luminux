package app.luminux.android

import androidx.annotation.RequiresApi
import android.net.LocalSocket
import android.system.Os
import java.io.DataInputStream
import java.io.DataOutputStream
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.IntBuffer
import java.nio.channels.FileChannel

internal interface DesktopFrames {
    val cursor:GuestCursor?
    val pixelUpdate:Boolean
    val hasFrame:Boolean
    val left:Int
    val top:Int
    val right:Int
    val bottom:Int
    fun handshake()
    fun request(incremental:Boolean)
    fun receive(pixels:IntArray):Boolean
}

// wl_shm formats are native-endian. Normalize both channel orders to
// opaque Android color ints. The guest cannot supply offsets or dimensions.
internal fun readSharedFrame(tag:Int,source:IntBuffer,pixels:IntArray,width:Int) {
    require(tag in 64..67 && width>0 && pixels.size%width==0 && source.capacity()==pixels.size)
    source.rewind()
    if(tag and 1==0) source.get(pixels)
    else for(offset in pixels.size-width downTo 0 step width) source.get(pixels,offset,width)
    if(tag and 2==0) {
        for(i in pixels.indices) pixels[i]=pixels[i] or 0xff000000.toInt()
    } else {
        for(i in pixels.indices) {
            val p=pixels[i]
            pixels[i]=0xff000000.toInt() or (p and 0xff00) or ((p and 255) shl 16) or ((p shr 16) and 255)
        }
    }
}

// Wire order for request 12. Even with a DMA-BUF capture destination,
// Android reads a sealed shared-memory slot, never an untrusted GPU handle.
internal enum class WaylandCapturePath(val label:String) {
    WLR_SHM("wlr screencopy · Shared memory"),
    EXT_SHM("ext image copy · Shared memory"),
    EXT_DMABUF("ext image copy · DMA-BUF to shared memory · Damage tiles"),
    WLR_FALLBACK("wlr screencopy · Shared memory after ext failure"),
    EXT_FALLBACK("ext image copy · Shared memory after DMA-BUF failure"),
    CUTEFISH_DIRECT("Cutefish · Direct shared memory · Damage tiles")
}

// Only a received frame proves the active route. Live output changes can
// switch the session to labwc capture even when direct frames were requested.
internal fun WaylandCapturePath?.cutefishSource()=when(this) {
    null -> "Waiting for frames"
    WaylandCapturePath.CUTEFISH_DIRECT -> "Direct Cutefish frames"
    else -> "Outer labwc session"
}

// Type 12 carries a fixed header followed by the usual damage rows. Keep
// both offsets local. The slot byte only confirms the expected sequence.
internal class WaylandCapture(initial:DesktopSize,private val storage:ByteBuffer) {
    companion object {
        const val SLOT_BYTES=1920*1080*4
        const val BYTES=SLOT_BYTES*2
        private val sizes=Resolution.entries.map { it.standard }
    }
    init { require(storage.capacity()==BYTES) }
    private val header=ByteBuffer.allocate(20).order(ByteOrder.LITTLE_ENDIAN)
    var size=initial
        private set
    private var slot=1
    private fun regions()=Array(2) { index ->
        val start=index*SLOT_BYTES
        val region=storage.duplicate()
        region.position(start)
        region.limit(start+size.width*size.height*4)
        region.slice().order(ByteOrder.LITTLE_ENDIAN)
    }
    private var views=regions()
    private var ints=Array(2) { views[it].asIntBuffer() }
    val mapped get()=views[slot]
    val words get()=ints[slot]
    val tag get()=header.get(0).toInt()
    val setupUs get()=header.getInt(3)
    val captureUs get()=header.getInt(7)
    val rearmUs get()=header.getInt(11)
    var path=WaylandCapturePath.WLR_SHM
        private set
    val commitToReadyUs get()=header.getInt(16)
    private var reading=false
    fun releaseCode():Int {
        check(reading)
        reading=false
        return 10+slot
    }
    private var changes=FrameDamage.Reader(size)
    val damage get()=changes.damage
    fun read(input:DataInputStream) {
        check(!reading)
        input.readFully(header.array())
        require(tag in 64..67 && header.get(2).toInt()==(slot xor 1))
        require(setupUs>=0 && captureUs>=0 && rearmUs>=0)
        require(commitToReadyUs in -1..captureUs)
        val nextPath=requireNotNull(WaylandCapturePath.entries.getOrNull(header.get(15).toInt() and 255))
        val mode=requireNotNull(sizes.getOrNull(header.get(1).toInt()))
        // Damage is relative to the previous capture on this path. Start a
        // new history on fallback even if the size and channel order match.
        if(mode!=size || path!=nextPath) changes=FrameDamage.Reader(mode)
        path=nextPath
        if(mode!=size) {
            size=mode
            views=regions()
            ints=Array(2) { views[it].asIntBuffer() }
        }
        input.readFully(changes.packet)
        changes.accept(tag)
        slot=slot xor 1
        reading=true
    }
}

@RequiresApi(30)
internal class WaylandFrames(private val socket:LocalSocket,private val input:DataInputStream,
        private val output:DataOutputStream,private val initial:DesktopSize):DesktopFrames {
    private lateinit var capture:WaylandCapture
    val size get()=capture.size
    val mapped get()=capture.mapped
    val words get()=capture.words
    val tag get()=capture.tag
    val damage get()=capture.damage
    val setupUs get()=capture.setupUs
    val captureUs get()=capture.captureUs
    val rearmUs get()=capture.rearmUs
    val path get()=capture.path
    val commitToReadyUs get()=capture.commitToReadyUs
    fun awaitFrame()=capture.read(input)
    fun decode(pixels:IntArray)=readSharedFrame(tag,words,pixels,size.width)
    override val cursor:GuestCursor?=null
    override val pixelUpdate=true
    override val hasFrame=true
    override val left=0
    override val top=0
    override val right get()=size.width
    override val bottom get()=size.height
    override fun handshake() {
        // A fixed sealed region with two independent maximum-size slots.
        val bytes=WaylandCapture.BYTES.toLong()
        // Linux ARM64 MFD_CLOEXEC | MFD_ALLOW_SEALING, F_ADD_SEALS and
        // F_SEAL_SEAL | F_SEAL_SHRINK | F_SEAL_GROW. The compositor needs
        // writable pixels, but must not truncate the mapped region.
        val fd=Os.memfd_create("luminux-wl",3)
        try {
            Os.ftruncate(fd,bytes)
            Os.fcntlInt(fd,1033,7)
            FileInputStream(fd).use { stream ->
                capture=WaylandCapture(initial,stream.channel.map(FileChannel.MapMode.READ_ONLY,0,bytes))
                socket.setFileDescriptorsForSend(arrayOf(fd))
                try { output.writeByte('W'.code) }
                finally { socket.setFileDescriptorsForSend(null) }
            }
        } finally { if(fd.valid()) Os.close(fd) }
    }
    override fun request(incremental:Boolean)=synchronized(output) {
        // Start with both slots. Return the exact slot only after the
        // last CPU read, including bitmap fallback and motion sampling.
        output.writeByte(if(incremental) capture.releaseCode() else 12)
    }
    override fun receive(pixels:IntArray):Boolean {
        awaitFrame()
        decode(pixels)
        return true
    }
}
