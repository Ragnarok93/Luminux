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

@RequiresApi(30)
internal class WaylandFrames(private val socket:LocalSocket,private val input:DataInputStream,
        private val output:DataOutputStream,initial:DesktopSize):DesktopFrames {
    var size=initial
        private set
    private lateinit var storage:ByteBuffer
    lateinit var mapped:ByteBuffer
        private set
    lateinit var words:IntBuffer
        private set
    var tag=0
        private set
    private var changes=FrameDamage.Reader(size)
    val damage get()=changes.damage
    fun awaitFrame() {
        tag=input.readUnsignedByte()
        require(tag in 64..67)
        val mode=Resolution.entries[input.readUnsignedByte()].standard
        if(mode!=size) {
            size=mode
            changes=FrameDamage.Reader(size)
            remap()
        }
        input.readFully(changes.packet)
        changes.accept(tag)
    }
    fun decode(pixels:IntArray)=readSharedFrame(tag,words,pixels,size.width)
    override val cursor:GuestCursor?=null
    override val pixelUpdate=true
    override val hasFrame=true
    override val left=0
    override val top=0
    override val right get()=size.width
    override val bottom get()=size.height
    private fun remap() {
        val region=storage.duplicate()
        region.limit(size.width*size.height*4)
        mapped=region.slice().order(ByteOrder.LITTLE_ENDIAN)
        words=mapped.asIntBuffer()
    }
    override fun handshake() {
        // Reserve one fixed and sealed maximum-size region. Never map a
        // length supplied by Linux, even during an output mode switch.
        val bytes=1920L*1080*4
        // Linux ARM64 MFD_CLOEXEC | MFD_ALLOW_SEALING, F_ADD_SEALS and
        // F_SEAL_SEAL | F_SEAL_SHRINK | F_SEAL_GROW. The compositor needs
        // writable pixels, but must not truncate the mapped region.
        val fd=Os.memfd_create("luminux-wl",3)
        try {
            Os.ftruncate(fd,bytes)
            Os.fcntlInt(fd,1033,7)
            FileInputStream(fd).use { stream ->
                storage=stream.channel.map(FileChannel.MapMode.READ_ONLY,0,bytes)
                remap()
                socket.setFileDescriptorsForSend(arrayOf(fd))
                try { output.writeByte('W'.code) }
                finally { socket.setFileDescriptorsForSend(null) }
            }
        } finally { if(fd.valid()) Os.close(fd) }
    }
    override fun request(incremental:Boolean)=synchronized(output) {
        // The guest may reuse the buffer only after Android has consumed it.
        output.writeByte(7)
    }
    override fun receive(pixels:IntArray):Boolean {
        awaitFrame()
        decode(pixels)
        return true
    }
}
