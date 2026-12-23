package app.luminux.android

import android.annotation.TargetApi
import android.app.Service
import android.content.*
import android.graphics.SurfaceTexture
import android.os.*
import android.view.Surface
import android.view.TextureView
import java.nio.ByteBuffer

private const val OPEN=1
private const val FRAME=2
private const val CLOSE=3
private const val ERROR=4

// A driver crash must not take the manager, RFB reader or Linux session down.
// This process still has the application's UID. Only import trusted code.
@TargetApi(27)
class DisplayService:Service() {
    private external fun create(surface:Surface,w:Int,h:Int,path:String,lib:String,hooks:String,family:Int):Long
    private external fun present(handle:Long,pixels:ByteBuffer):String?
    private external fun release(handle:Long)

    private class Output(val ptr:Long,val bytes:ByteBuffer,val label:String)
    private val outputs=mutableMapOf<IBinder,Output>()
    private val worker=HandlerThread("Vulkan display")
    private lateinit var handler:Handler

    override fun onCreate() {
        super.onCreate()
        worker.start()
        handler=Handler(worker.looper){ message -> handle(message);true }
    }
    override fun onBind(intent:Intent):IBinder=Messenger(handler).binder
    private fun close(key:IBinder) {
        outputs.remove(key)?.let {
            SharedMemory.unmap(it.bytes)
            release(it.ptr)
        }
    }

    @Suppress("DEPRECATION")
    private fun handle(m:Message) {
        val reply=m.replyTo ?: return
        val key=reply.binder
        try {
            when(m.what) {
                OPEN -> {
                    close(key)
                    val surface=checkNotNull(m.data.getParcelable<Surface>("surface"))
                    try {
                        checkNotNull(m.data.getParcelable<SharedMemory>("shm")).use { memory ->
                            val res=Resolution.entries.first { it.width==m.arg1 && it.height==m.arg2 }
                            check(memory.size==res.width*res.height*4)
                            val store=driverStore(this)
                            val id=checkNotNull(m.data.getString("id"))
                            val driver=store.verify(id) ?: error("Package missing or changed")
                            check(id!=CANVAS)
                            val issue=driver.issue(hardwareFamily(rendererName()))
                            if(issue!=null) error(issue)
                            val path=if(id==SYSTEM) "" else store.directory(id).absolutePath+"/"
                            System.loadLibrary("luminux-display")
                            val mapped=memory.mapReadOnly()
                            try {
                                val ptr=create(surface,res.width,res.height,path,driver.lib,
                                    applicationInfo.nativeLibraryDir,driver.family?.code ?: 0)
                                check(ptr!=0L) { "Vulkan could not start with ${driver.name}" }
                                outputs[key]=Output(ptr,mapped,driver.name)
                            } catch(t:Throwable) { SharedMemory.unmap(mapped);throw t }
                        }
                    } finally { surface.release() }
                    reply.send(Message.obtain(null,OPEN))
                }
                FRAME -> {
                    val output=checkNotNull(outputs[key])
                    val gpu=present(output.ptr,output.bytes) ?: error("Vulkan presentation stopped")
                    reply.send(Message.obtain(null,FRAME).apply {
                        data=Bundle().apply { putString("result","${output.label} · $gpu") }
                    })
                }
                CLOSE -> close(key)
            }
        } catch(t:Throwable) {
            close(key)
            runCatching { reply.send(Message.obtain(null,ERROR).apply {
                data=Bundle().apply { putString("result",if(t is IllegalStateException) t.message else null) }
            }) }
        }
    }
    override fun onDestroy() {
        handler.post { outputs.keys.toList().forEach(::close) }
        worker.quitSafely()
        super.onDestroy()
    }
}

// One frame in flight per view. Only the newest complete desktop is submitted on ACK.
@TargetApi(27)
internal class VulkanView(context:Context,private val link:DesktopLink,private val mirror:Boolean,
                          private val changed:(Boolean)->Unit):TextureView(context),TextureView.SurfaceTextureListener {
    private val app=context.applicationContext
    private val main=Handler(Looper.getMainLooper())
    private var current:Channel?=null
    private fun report(value:String) {
        if(mirror) link.monitor=value else link.presentation=value
    }
    init {
        alpha=0.01f // Keep the texture eligible for creation until the first submitted frame.
        surfaceTextureListener=this
        isFocusable=false
    }

    override fun onSurfaceTextureAvailable(texture:SurfaceTexture,w:Int,h:Int) {
        texture.setDefaultBufferSize(link.size.width,link.size.height)
        current?.stop()
        alpha=0.01f
        val connection=Channel(texture)
        current=connection
        connection.start()
    }
    override fun onSurfaceTextureSizeChanged(texture:SurfaceTexture,w:Int,h:Int) {
        texture.setDefaultBufferSize(link.size.width,link.size.height)
    }
    override fun onSurfaceTextureUpdated(texture:SurfaceTexture) {}
    override fun onSurfaceTextureDestroyed(texture:SurfaceTexture):Boolean {
        current?.stop()
        current=null
        if(mirror) link.monitor=null
        return true
    }
    fun refresh() { current?.drawLatest() }

    private inner class Channel(private val texture:SurfaceTexture):ServiceConnection {
        private var remote:Messenger?=null
        private var bound=false
        private var closed=false
        private var busy=true
        private var sent=-1
        private var memory:SharedMemory?=null
        private var mapped:ByteBuffer?=null
        private val timeout=Runnable { fail("Graphics driver timed out") }
        private val responses=Messenger(Handler(Looper.getMainLooper()) { m ->
            if(!closed) {
                main.removeCallbacks(timeout)
                if(m.what==ERROR) fail(m.data.getString("result") ?: "Graphics driver unavailable")
                else {
                    if(m.what==FRAME) {
                        report(m.data.getString("result") ?: "Vulkan")
                        if(alpha<1f) { alpha=1f;changed(true) }
                    }
                    busy=false
                    drawLatest()
                }
            }
            true
        })
        fun start() {
            report("Starting Vulkan…")
            main.postDelayed(timeout,15000)
            bound=runCatching {
                app.bindService(Intent(app,DisplayService::class.java),this,Context.BIND_AUTO_CREATE)
            }.getOrDefault(false)
            if(!bound) fail("Display service unavailable")
        }
        override fun onServiceConnected(name:ComponentName,binder:IBinder) {
            if(closed) return
            try {
                remote=Messenger(binder)
                val size=link.size
                val shm=SharedMemory.create("desktop",size.width*size.height*4)
                memory=shm
                mapped=shm.mapReadWrite()
                check(shm.setProtect(android.system.OsConstants.PROT_READ))
                val surface=Surface(texture)
                try {
                    remote!!.send(Message.obtain(null,OPEN,size.width,size.height).apply {
                        replyTo=responses
                        data=Bundle().apply {
                            putParcelable("surface",surface)
                            putParcelable("shm",shm)
                            putString("id",link.driver)
                        }
                    })
                } finally { surface.release() }
            } catch(_:Exception) { fail("Display setup failed") }
        }
        override fun onServiceDisconnected(name:ComponentName)=fail("Graphics process stopped")
        override fun onBindingDied(name:ComponentName)=fail("Graphics connection lost")
        fun drawLatest() {
            if(closed || busy || sent==link.revision) return
            val bitmap=link.frame ?: return
            try {
                busy=true
                sent=link.revision
                val buffer=checkNotNull(mapped)
                buffer.clear()
                bitmap.copyPixelsToBuffer(buffer)
                main.postDelayed(timeout,5000)
                remote!!.send(Message.obtain(null,FRAME).apply { replyTo=responses })
            } catch(_:Exception) { fail("Frame transfer failed") }
        }
        private fun fail(reason:String) {
            if(closed) return
            report("$reason · Using Android default")
            stop()
        }
        fun stop() {
            if(closed) return
            closed=true
            main.removeCallbacks(timeout)
            alpha=0f
            changed(false)
            runCatching { remote?.send(Message.obtain(null,CLOSE).apply { replyTo=responses }) }
            if(bound) runCatching { app.unbindService(this) }
            mapped?.let { SharedMemory.unmap(it) }
            memory?.close()
        }
    }
}
