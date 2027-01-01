// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.input.InputManager
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.annotation.RequiresApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.Closeable
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.nio.file.StandardOpenOption.WRITE
import java.util.UUID
import kotlin.math.roundToInt
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel

// Android's BATTERY_STATUS_* and hardware.BatteryState.STATUS_* have the
// same values. Keep the guest protocol independent of those constants.
internal data class BatteryReading(val percent:Int,val state:Int) {
    init { require(percent in 0..100 && state in 0..4) }
    companion object {
        private fun wireState(value:Int)=when(value) {
            BatteryManager.BATTERY_STATUS_DISCHARGING -> 1
            BatteryManager.BATTERY_STATUS_CHARGING -> 2
            BatteryManager.BATTERY_STATUS_FULL -> 3
            BatteryManager.BATTERY_STATUS_NOT_CHARGING -> 4
            else -> 0
        }

        fun phone(intent:Intent):BatteryReading? {
            if(intent.action!=Intent.ACTION_BATTERY_CHANGED ||
                !intent.getBooleanExtra(BatteryManager.EXTRA_PRESENT,true)) return null
            val level=intent.getIntExtra(BatteryManager.EXTRA_LEVEL,-1)
            val scale=intent.getIntExtra(BatteryManager.EXTRA_SCALE,-1)
            if(scale<=0 || level !in 0..scale) return null
            return BatteryReading((level*100.0/scale).roundToInt(),wireState(intent.getIntExtra(BatteryManager.EXTRA_STATUS,0)))
        }

        fun accessory(present:Boolean,capacity:Float,status:Int):BatteryReading? {
            if(!present || !capacity.isFinite() || capacity !in 0f..1f) return null
            return BatteryReading((capacity*100).roundToInt(),wireState(status))
        }
    }
}

internal const val DOCK_AUTO="auto"
internal const val DOCK_OFF="off"
private val lapdockName=Regex("""(?i)\b(dopesplay|dr[ -]?1566|lap[ -]?dock|nexdock)\b""")

// Names and device identifiers remain on Android. Only the two readings
// cross the display session boundary, never a descriptor, command or path.
internal data class DockSource(val key:String,val name:String,val reading:BatteryReading?) {
    val recognized get()=lapdockName.containsMatchIn(name)
}

internal fun chooseDock(sources:List<DockSource>,key:String):BatteryReading? {
    if(key==DOCK_OFF) return null
    val candidates=sources.filter { it.reading!=null && (if(key==DOCK_AUTO) it.recognized else it.key==key) }
    // One dock can expose several HID collections. Never guess between
    // competing devices or conflicting readings for a shared descriptor.
    if(candidates.map { it.key }.distinct().size!=1) return null
    return candidates.mapNotNull { it.reading }.distinct().singleOrNull()
}

@RequiresApi(31)
private fun readDockSources(manager:InputManager,selected:String,inspect:Boolean):List<DockSource> {
    val sources=manager.inputDeviceIds.asSequence().mapNotNull { id ->
        runCatching {
            val device=manager.getInputDevice(id) ?: return@runCatching null
            if(device.isVirtual || !device.isExternal || device.descriptor.isBlank()) return@runCatching null
            val key="input:"+device.descriptor
            val name=device.name.filterNot { it.isISOControl() || it.category==CharCategory.FORMAT }
                .take(80).trim().ifEmpty { "External input device" }
            if(!inspect && (if(selected==DOCK_AUTO) !lapdockName.containsMatchIn(name) else selected!=key))
                return@runCatching null
            val reading=runCatching {
                val state=device.batteryState
                BatteryReading.accessory(state.isPresent,state.capacity,state.status)
            }.getOrNull()
            DockSource(key,name,reading)
        }.getOrNull()
    }
    return sources.groupBy { it.key }.map { (key,group) ->
        val source=group.firstOrNull { it.recognized } ?: group.first()
        source.copy(reading=chooseDock(group,key))
    }.sortedBy { it.name }
}

internal fun batteryRecord(phone:BatteryReading?,dock:BatteryReading?):String {
    fun fields(reading:BatteryReading?)=if(reading==null) "-1 0" else "${reading.percent} ${reading.state}"
    return "v1 ${fields(phone)} ${fields(dock)}\n"
}

internal fun publishBattery(directory:File,record:String) {
    publishDesktopStatus(directory,"luminux-battery",record)
}

internal fun publishDesktopStatus(directory:File,name:String,record:String) {
    require(name=="luminux-battery" || name=="luminux-device" || name=="luminux-monitor")
    val dir=directory.toPath()
    val dest=dir.resolve(name)
    // Write through an exclusively created descriptor. Replacing a symlink
    // in the guest-writable exchange must never write through its target.
    val stage=dir.resolve(".status-"+UUID.randomUUID())
    val output=Files.newOutputStream(stage,CREATE_NEW,WRITE,NOFOLLOW_LINKS)
    try {
        output.use { it.write(record.toByteArray(Charsets.US_ASCII)) }
        Files.move(stage,dest,ATOMIC_MOVE,REPLACE_EXISTING)
    } finally {
        Files.deleteIfExists(stage)
    }
}

// Owned by one native desktop, independent of Activity and display changes.
// Broadcasts and input callbacks run on main. A slow accessory cannot hold
// up phone updates or file publication.
internal class DesktopBattery(private val app:Context,private val directory:File,id:String):
    Closeable,InputManager.InputDeviceListener {
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.Main.immediate)
    private val records=Channel<String>(Channel.CONFLATED)
    private val scans=Channel<Unit>(Channel.CONFLATED)
    private val prefs=app.getSharedPreferences("desktops",Context.MODE_PRIVATE)
    private val preference="dockBattery-$id"
    var selected by mutableStateOf(prefs.getString(preference,DOCK_AUTO) ?: DOCK_AUTO)
        private set
    var sources by mutableStateOf(emptyList<DockSource>())
        private set
    var scanning by mutableStateOf(false)
        private set
    private var inspecting=false
    private var generation=0L
    private var registered=false
    private var manager:InputManager?=null
    private var phone:BatteryReading?=null
    private val receiver=object:BroadcastReceiver() {
        override fun onReceive(context:Context,intent:Intent) {
            if(intent.action==Intent.ACTION_BATTERY_CHANGED && scope.isActive) {
                phone=BatteryReading.phone(intent)
                publish()
            }
        }
    }

    private fun publish() {
        records.trySend(batteryRecord(phone,chooseDock(sources,selected)))
    }

    private fun refresh(clear:Boolean=false) {
        if(!scope.isActive || manager==null) return
        generation++
        if(clear) {
            sources=emptyList()
            publish()
        }
        scans.trySend(Unit)
    }

    fun inspect(active:Boolean) {
        inspecting=active
        scanning=active && manager!=null
        refresh()
    }

    fun select(key:String) {
        if(!scope.isActive || (key!=DOCK_AUTO && key!=DOCK_OFF && sources.none { it.key==key && it.reading!=null })) return
        selected=key
        prefs.edit().putString(preference,key).apply()
        publish()
        refresh()
    }

    override fun onInputDeviceAdded(deviceId:Int)=refresh()
    override fun onInputDeviceChanged(deviceId:Int)=refresh()
    override fun onInputDeviceRemoved(deviceId:Int)=refresh(clear=true)

    fun start() {
        scope.launch(Dispatchers.IO) {
            var previous:String?=null
            for(record in records) {
                if(record!=previous && runCatching { publishBattery(directory,record) }.isSuccess) previous=record
            }
        }
        val filter=IntentFilter(Intent.ACTION_BATTERY_CHANGED)
        runCatching {
            val sticky=if(Build.VERSION.SDK_INT>=33)
                app.registerReceiver(receiver,filter,Context.RECEIVER_NOT_EXPORTED)
            else app.registerReceiver(receiver,filter)
            registered=true
            sticky?.let { receiver.onReceive(app,it) }
        }
        if(Build.VERSION.SDK_INT<31) return
        val inputs=app.getSystemService(InputManager::class.java) ?: return
        manager=inputs
        runCatching { inputs.registerInputDeviceListener(this,Handler(Looper.getMainLooper())) }
        scope.launch {
            for(signal in scans) {
                val epoch=generation
                val key=selected
                val all=inspecting
                val current=withContext(Dispatchers.IO) {
                    runCatching { readDockSources(inputs,key,all) }.getOrDefault(emptyList())
                }
                if(epoch!=generation) continue
                scanning=false
                sources=current
                publish()
            }
        }
        // Input callbacks cover hotplug, but a charge change alone might
        // produce no callback. Resample at low frequency while connected.
        scope.launch {
            while(isActive) {
                refresh()
                delay(30_000)
            }
        }
    }

    override fun close() {
        scope.cancel()
        if(registered) runCatching { app.unregisterReceiver(receiver) }
        registered=false
        runCatching { manager?.unregisterInputDeviceListener(this) }
        manager=null
    }
}
