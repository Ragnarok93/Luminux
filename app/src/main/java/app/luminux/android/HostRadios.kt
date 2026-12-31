// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.Manifest
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.TetheringInterface
import android.net.TetheringManager
import android.net.wifi.WifiInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.PowerManager
import androidx.annotation.RequiresApi
import java.io.Closeable
import java.io.File
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive

// Only publish the route visible to Luminux. Do not enumerate other networks,
// paired devices, SSIDs or VPN packages, or infer that a VPN covers every app.
internal object HostRadios {
    private const val UNKNOWN="Unavailable"
    private const val BT_ACCESS="bluetooth-access"

    private fun radio(context:Context,key:String):String = try {
        when(key) {
            "wifi" -> when(context.applicationContext.getSystemService(WifiManager::class.java)?.wifiState) {
                WifiManager.WIFI_STATE_ENABLED -> "On"
                WifiManager.WIFI_STATE_DISABLED -> "Off"
                WifiManager.WIFI_STATE_ENABLING -> "Turning on"
                WifiManager.WIFI_STATE_DISABLING -> "Turning off"
                else -> UNKNOWN
            }
            "bluetooth" -> when(context.getSystemService(BluetoothManager::class.java)?.adapter?.state) {
                BluetoothAdapter.STATE_ON -> "On"
                BluetoothAdapter.STATE_OFF -> "Off"
                BluetoothAdapter.STATE_TURNING_ON -> "Turning on"
                BluetoothAdapter.STATE_TURNING_OFF -> "Turning off"
                else -> UNKNOWN
            }
            "saver" -> when(context.getSystemService(PowerManager::class.java)?.isPowerSaveMode) {
                true -> "On"
                false -> "Off"
                null -> UNKNOWN
            }
            else -> UNKNOWN
        }
    } catch(_:SecurityException) {
        if(key=="bluetooth" && Build.VERSION.SDK_INT>=31 &&
            context.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)!=PackageManager.PERMISSION_GRANTED)
            BT_ACCESS else UNKNOWN
    } catch(_:RuntimeException) { UNKNOWN }

    internal fun route(caps:NetworkCapabilities):Map<String,String> {
        val vpn=caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
        val link=when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "Ethernet"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "Mobile data"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH) -> "Bluetooth"
            vpn -> "VPN"
            else -> "Other"
        }
        val internet=when {
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_CAPTIVE_PORTAL) -> "Sign in required"
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) -> "Validated"
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) -> "Not validated"
            else -> "Local only"
        }
        val metered=when {
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) -> "No"
            Build.VERSION.SDK_INT>=30 &&
                caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_TEMPORARILY_NOT_METERED) -> "Temporarily unmetered"
            else -> "Yes"
        }
        return mapOf("network" to link,"internet" to internet,"metered" to metered,
            "vpn" to if(vpn) "Active for Luminux" else "Not on this route")
    }

    // Never inspect proxy addresses, DNS server names or Wi-Fi identifiers.
    // Only the current transport's negotiated link speed is relevant here.
    internal fun metadata(caps:NetworkCapabilities,privateDns:Boolean?,proxy:Boolean?):Map<String,String> {
        val speed=if(Build.VERSION.SDK_INT>=31 && caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI))
            runCatching { (caps.transportInfo as? WifiInfo)?.linkSpeed }.getOrNull() else null
        return mapOf(
            "speed" to (speed?.takeIf { it>0 }?.let { "$it Mbps" } ?: UNKNOWN),
            "dns" to when(privateDns) { true -> "Active"; false -> "Inactive"; null -> UNKNOWN },
            "proxy" to when(proxy) { true -> "Yes"; false -> "No"; null -> UNKNOWN }
        )
    }

    fun status(context:Context):Map<String,String> = buildMap {
        put("wifi",radio(context,"wifi"))
        put("bluetooth",radio(context,"bluetooth").let { if(it==BT_ACCESS) "Permission needed" else it })
        for(key in listOf("network","internet","metered","vpn","datasaver","speed","dns","proxy")) put(key,UNKNOWN)
        val manager=runCatching { context.getSystemService(ConnectivityManager::class.java) }.getOrNull()
            ?: return@buildMap
        put("datasaver",when(runCatching { manager.restrictBackgroundStatus }.getOrNull()) {
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_DISABLED -> "Off"
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED -> "On"
            ConnectivityManager.RESTRICT_BACKGROUND_STATUS_WHITELISTED -> "On, Luminux exempt"
            else -> UNKNOWN
        })
        // A vanished route between these two calls is transient, not proof
        // of a disconnected VPN or a free connection.
        val active=try { manager.activeNetwork } catch(_:RuntimeException) { return@buildMap }
        if(active==null) {
            put("network","Offline")
            put("internet","Offline")
            put("vpn","No default network")
        } else runCatching { manager.getNetworkCapabilities(active) }.getOrNull()?.let { caps ->
            val dns=if(Build.VERSION.SDK_INT>=28)
                runCatching { manager.getLinkProperties(active)?.isPrivateDnsActive }.getOrNull() else null
            // Android's global HTTP proxy overrides the link's own proxy.
            val proxy=runCatching { manager.defaultProxy!=null }.getOrNull()
            if(runCatching { manager.activeNetwork }.getOrNull()==active) {
                putAll(route(caps))
                putAll(metadata(caps,dns,proxy))
            }
        }
    }

    // An API 36 callback reports real Wi-Fi tethering, unlike the client
    // Wi-Fi switch or a local-only hotspot. Register only while visible.
    fun watchHotspot(context:Context,onState:(String)->Unit):Closeable {
        if(Build.VERSION.SDK_INT>=36) {
            try { return Hotspot.watch(context,onState) } catch(_:RuntimeException) { /* OEM restriction */ }
        }
        return Closeable {}
    }

    @RequiresApi(36)
    private object Hotspot {
        fun watch(context:Context,onState:(String)->Unit):Closeable {
            val manager=context.getSystemService(TetheringManager::class.java) ?: return Closeable {}
            var active=true
            val observer=object:TetheringManager.TetheringEventCallback {
                override fun onTetheredInterfacesChanged(interfaces:Set<TetheringInterface>) {
                    if(active) onState(if(interfaces.any { it.type==TetheringManager.TETHERING_WIFI }) "On" else "Off")
                }
            }
            manager.registerTetheringEventCallback(context.mainExecutor,observer)
            return Closeable {
                active=false
                runCatching { manager.unregisterTetheringEventCallback(observer) }
            }
        }
    }

    // These are host constants only. Nothing from the guest becomes shell
    // text. Reading status, opening Settings and running PRoot never call su.
    private val commands=mapOf(
        "wifi-on" to "exec /system/bin/cmd wifi set-wifi-enabled enabled",
        "wifi-off" to "exec /system/bin/cmd wifi set-wifi-enabled disabled",
        "bluetooth-on" to "exec /system/bin/cmd bluetooth_manager enable",
        "bluetooth-off" to "exec /system/bin/cmd bluetooth_manager disable",
        "saver-on" to "exec /system/bin/cmd power set-mode 1",
        "saver-off" to "exec /system/bin/cmd power set-mode 0"
    )

    suspend fun setPointer(setting:PointerSetting,value:Int,chroot:Boolean,owner:Boolean):Boolean {
        val command=setting.command(value,chroot,owner,Build.VERSION.SDK_INT) ?: return false
        return execute(command)
    }

    private suspend fun execute(command:String):Boolean {
        currentCoroutineContext().ensureActive()
        val process=ProcessBuilder("su","-c",command).redirectErrorStream(true)
            .redirectInput(File("/dev/null")).redirectOutput(File("/dev/null")).start()
        try {
            repeat(50) {
                currentCoroutineContext().ensureActive()
                if(process.waitFor(100,TimeUnit.MILLISECONDS)) return process.exitValue()==0
            }
            return false
        } finally {
            if(process.isAlive) process.destroyForcibly()
        }
    }

    suspend fun apply(context:Context,action:String,chroot:Boolean):String =
        change(action,chroot,{ radio(context,it) },::execute)

    internal suspend fun change(action:String,chroot:Boolean,read:(String)->String,
                                execute:suspend (String)->Boolean):String {
        if(!chroot) return "Requires an authorized chroot session"
        val command=commands[action] ?: return "Unsupported control"
        val key=action.substringBefore('-')
        val target=if(action.endsWith("-on")) "On" else "Off"
        val before=read(key)
        if(before==BT_ACCESS) return BT_ACCESS
        if(before==target) return "Already " + target.lowercase()
        if(before!="On" && before!="Off") return "Check the current state in Android"
        val started=try { execute(command) } catch(_:java.io.IOException) { false }
            catch(_:SecurityException) { false }
        if(!started) return "Android could not apply this change"
        // AOSP cmd can report success before a radio has switched, or
        // despite a manufacturer or power policy refusing the change.
        repeat(21) {
            if(it>0) delay(250)
            if(read(key)==target) return "Updated"
        }
        return "Change not confirmed. Check Android settings."
    }
}
