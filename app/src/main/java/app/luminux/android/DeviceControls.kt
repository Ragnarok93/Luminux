// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.KeyguardManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*

internal enum class DeviceKind { MEDIA, WINDOW, SYSTEM, ROOT, CHOOSER }

// Only repeatable controls are available from Cutefish. System changes,
// radio controls and permission-bearing pickers are host toolbar actions.
internal enum class DeviceAction(val token:String,val title:String,val kind:DeviceKind):CutefishRequest {
    WIFI_ON("wifi-on","Turn on Wi-Fi",DeviceKind.ROOT),
    WIFI_OFF("wifi-off","Turn off Wi-Fi",DeviceKind.ROOT),
    BT_ON("bluetooth-on","Turn on Bluetooth",DeviceKind.ROOT),
    BT_OFF("bluetooth-off","Turn off Bluetooth",DeviceKind.ROOT),
    SAVER_ON("saver-on","Turn on Battery Saver",DeviceKind.ROOT),
    SAVER_OFF("saver-off","Turn off Battery Saver",DeviceKind.ROOT),
    WIFI("wifi-networks","Wi-Fi networks",DeviceKind.CHOOSER),
    BLUETOOTH("bluetooth-devices","Nearby devices",DeviceKind.CHOOSER),
    VPN("vpn-profiles","IKEv2 VPN",DeviceKind.CHOOSER),
    OUTPUT("audio-output","Desktop audio output",DeviceKind.CHOOSER),
    RATES("display-rates","Desktop display",DeviceKind.CHOOSER),
    INPUT("input-method","Android keyboard",DeviceKind.CHOOSER),
    POINTER("pointer-controls","Mouse and touchpad",DeviceKind.CHOOSER),
    UP("volume-up","Raise media volume",DeviceKind.MEDIA),
    DOWN("volume-down","Lower media volume",DeviceKind.MEDIA),
    MUTE("mute","Mute media",DeviceKind.MEDIA),
    UNMUTE("unmute","Unmute media",DeviceKind.MEDIA),
    BRIGHTER("brighter","Increase Luminux brightness",DeviceKind.WINDOW),
    DIMMER("dimmer","Reduce Luminux brightness",DeviceKind.WINDOW),
    RESET("brightness-reset","Use system brightness",DeviceKind.WINDOW),
    AWAKE("awake-on","Keep the screen awake",DeviceKind.WINDOW),
    SLEEP("awake-off","Allow the screen to sleep",DeviceKind.WINDOW),
    AUTO("rotation-on","Enable auto-rotate",DeviceKind.SYSTEM),
    LOCK("rotation-off","Disable auto-rotate",DeviceKind.SYSTEM),
    SHORT("timeout-30","Set screen timeout to 30 seconds",DeviceKind.SYSTEM),
    MEDIUM("timeout-120","Set screen timeout to 2 minutes",DeviceKind.SYSTEM),
    LONG("timeout-600","Set screen timeout to 10 minutes",DeviceKind.SYSTEM),
    ADAPT_ON("adaptive-on","Enable adaptive brightness",DeviceKind.SYSTEM),
    ADAPT_OFF("adaptive-off","Disable adaptive brightness",DeviceKind.SYSTEM),
    HAPTIC_ON("haptics-on","Enable touch feedback",DeviceKind.SYSTEM),
    HAPTIC_OFF("haptics-off","Disable touch feedback",DeviceKind.SYSTEM),
    SOUND_ON("touchsound-on","Enable touch sounds",DeviceKind.SYSTEM),
    SOUND_OFF("touchsound-off","Disable touch sounds",DeviceKind.SYSTEM),
    CLOCK12("clock-12","Use a 12-hour phone clock",DeviceKind.SYSTEM),
    CLOCK24("clock-24","Use a 24-hour phone clock",DeviceKind.SYSTEM);

    fun available(chroot:Boolean)=kind!=DeviceKind.ROOT || chroot
    val repeatable get()=kind==DeviceKind.WINDOW || kind==DeviceKind.MEDIA
}

internal class DeviceAccess {
    private var trusted by mutableStateOf(emptySet<DeviceKind>())
    val hasPermission get()=trusted.isNotEmpty()
    fun allows(action:DeviceAction)=action.repeatable && action.kind in trusted
    fun allow(action:DeviceAction) { if(action.repeatable) trusted=trusted+action.kind }
    fun revoke() { trusted=emptySet() }

    var result by mutableStateOf("")
        private set
    var sequence by mutableIntStateOf(0)
        private set
    fun report(message:String) {
        result=message
        sequence++
    }
}

private val publicFields=setOf("network","internet","vpn","metered","datasaver","wifi","bluetooth",
    "hotspot","input","output","display","volume","brightness","awake","adaptive","rotation","timeout",
    "saver","battery","thermal","clock","haptics","touchsound","write","patch","platform","lock",
    "camera","microphone","speed","dns","proxy","seq","result","controls")

internal fun deviceRecord(chroot:Boolean,fields:Map<String,String>):String=buildString {
    appendLine(if(chroot) "mode=chroot" else "mode=proot")
    for(key in publicFields) {
        val value=fields[key] ?: continue
        if(value.length in 1..96 && value.all { it.code in 32..126 && it!='=' }) appendLine("$key=$value")
    }
}

internal fun Console.hostChroot()=mode==Mode.CHROOT && item.mode==Mode.CHROOT

internal fun canUseControls(console:Console,activity:MainActivity)=
    activity.resumed && !activity.isFinishing && !activity.isDestroyed && Sessions.visible===console &&
        Sessions.live[console.item.folder]===console && console.showDesktop && console.desktop?.ready==true &&
        !console.ending && console.exit==null && !console.confirmEnd && !console.bulkOpen &&
        !console.desktopLock.locked && !console.desktopLock.pending

internal fun canChangeDevice(console:Console,activity:MainActivity,action:DeviceAction)=
    canUseControls(console,activity) && !action.repeatable && action.available(console.hostChroot())

@Composable
internal fun DeviceStatus(console:Console,activity:MainActivity,interactive:Boolean) {
    val directory=console.exchangeDir ?: return
    val access=console.deviceAccess
    DisposableEffect(console,activity) {
        onDispose { HostPreferences.restore(activity) }
    }
    if(!interactive) return
    val app=activity.applicationContext
    var hotspot by remember(console) { mutableStateOf("Unavailable") }
    DisposableEffect(console,activity.resumeEpoch) {
        val observer=HostRadios.watchHotspot(app) { hotspot=it }
        onDispose { observer.close() }
    }
    // Only sample while the desktop is on screen. Skip identical records and
    // resample immediately after an interaction or a tethering change.
    LaunchedEffect(console,activity.resumeEpoch,access.sequence,hotspot,access.hasPermission) {
        val controls=if(access.hasPermission) "on" else "off"
        val tethering=hotspot
        val result=access.result
        val seq=access.sequence
        val root=console.hostChroot()
        withContext(Dispatchers.IO) {
            var previous:String?=null
            while(isActive) {
                val values=mutableMapOf(
                    "hotspot" to tethering,"write" to if(runCatching { Settings.System.canWrite(app) }.getOrDefault(false)) "Allowed" else "Ask",
                    "platform" to "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})",
                    "patch" to Build.VERSION.SECURITY_PATCH,
                    "camera" to "No desktop access","microphone" to "No desktop access",
                    "lock" to when(runCatching { app.getSystemService(KeyguardManager::class.java)?.isDeviceSecure }.getOrNull()) {
                        true -> "Configured"
                        false -> "Not configured"
                        null -> "Unavailable"
                    },
                    "result" to result, "seq" to seq.toString(), "controls" to controls)
                values.putAll(runCatching { HostRadios.status(app) }.getOrDefault(emptyMap()))
                values.putAll(runCatching { HostPreferences.status(activity) }.getOrDefault(emptyMap()))
                ensureActive()
                val record=deviceRecord(root,values)
                if(record!=previous && runCatching {
                    publishDesktopStatus(directory,"luminux-device",record)
                }.isSuccess) previous=record
                delay(5000)
            }
        }
    }
}

@Composable
internal fun DeviceApproval(console:Console,activity:MainActivity,action:DeviceAction,dismiss:()->Unit) {
    val access=console.deviceAccess
    var approved by remember(action) { mutableStateOf(false) }
    var ready by remember(action) { mutableStateOf(false) }
    val root=console.hostChroot()
    val grant=action.kind==DeviceKind.SYSTEM && !runCatching { Settings.System.canWrite(activity) }.getOrDefault(false)
    fun cancel() { access.report("Canceled"); dismiss() }
    LaunchedEffect(action,approved) {
        if(!canChangeDevice(console,activity,action)) {
            access.report("Control unavailable in this session")
            dismiss()
            return@LaunchedEffect
        }
        if(!approved) {
            delay(450)
            ready=true
            return@LaunchedEffect
        }
        val result=try {
            withContext(Dispatchers.IO) {
                ensureActive()
                if(action.kind==DeviceKind.ROOT)
                    HostRadios.apply(activity.applicationContext,action.token,root)
                else HostPreferences.apply(activity,action.token)
            }
        } catch(error:CancellationException) { throw error }
        catch(_:Exception) { "Change unavailable on this device" }
        if(!canChangeDevice(console,activity,action)) return@LaunchedEffect
        when(result) {
            "bluetooth-access" -> access.report("Allow Bluetooth access in Nearby devices first.")
            "write-access" -> access.report("Allow system changes and try again.")
            else -> access.report(result)
        }
        dismiss()
    }
    if(approved) return
    AlertDialog(onDismissRequest=::cancel,title={Text(action.title+"?")},text={
        Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(10.dp)) {
            Text(when(action.kind) {
                DeviceKind.ROOT -> "Luminux will request root for this one change on your phone. It can interrupt connections or disconnect your keyboard or mouse."
                DeviceKind.MEDIA -> "The media volume changes for Android apps and the desktop."
                DeviceKind.WINDOW -> "This affects the Luminux window while the desktop is open. Your external display may have its own controls."
                else -> if(grant) "Allow Luminux to modify system settings in Android. Return to Session details and choose this change again."
                    else "This changes the phone setting for all apps. It stays in effect after the desktop closes."
            })
        }
    },confirmButton={Button({
        if(canChangeDevice(console,activity,action)) {
            if(grant) {
                val intent=Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,Uri.fromParts("package",activity.packageName,null))
                access.report(if(runCatching { activity.startActivity(intent) }.isSuccess)
                    "After granting access, choose the setting again." else "System settings access is unavailable.")
                dismiss()
            } else {
                approved=true
            }
        }
    },enabled=ready){Text(if(grant) "Review access" else "Apply")}},
        dismissButton={TextButton(::cancel){Text("Cancel")}})
}

// Only called from the manager's Session details button. A guest marker
// cannot select these actions or cause a host dialog to be displayed.
@Composable
internal fun CutefishDeviceControls(console:Console) {
    val activity=androidx.activity.compose.LocalActivity.current as? MainActivity ?: return
    var selected by remember(console) { mutableStateOf<DeviceAction?>(null) }
    var extra by remember(console) { mutableStateOf(false) }
    val batteries=console.batteries
    Text("Device controls",style=MaterialTheme.typography.titleMedium)
    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
        for((name,action) in listOf("Wi-Fi" to DeviceAction.WIFI,"Bluetooth" to DeviceAction.BLUETOOTH))
            OutlinedButton({selected=action},Modifier.weight(1f).heightIn(min=48.dp),
                contentPadding=PaddingValues(horizontal=6.dp)) { Text(name) }
    }
    OutlinedButton({extra=!extra},Modifier.fillMaxWidth().heightIn(min=48.dp)) {
        Text(if(extra) "Hide device options" else "More device options")
    }
    if(extra) {
        if(batteries!=null) {
            var showing by remember(batteries) { mutableStateOf(false) }
            OutlinedButton({ showing=true },Modifier.fillMaxWidth().heightIn(min=48.dp)) { Text("Lapdock battery") }
            if(showing) LapdockDialog(batteries) { showing=false }
        }
        for(action in DeviceAction.entries) {
            if(action.repeatable || action==DeviceAction.WIFI || action==DeviceAction.BLUETOOTH ||
                !action.available(console.hostChroot())) continue
            OutlinedButton({ selected=action },Modifier.fillMaxWidth().heightIn(min=48.dp)) { Text(action.title) }
        }
        if(console.deviceAccess.result.isNotEmpty()) Text(console.deviceAccess.result)
    }
    selected?.let { action ->
        if(action.kind==DeviceKind.CHOOSER) ConnectionDialog(activity,action,console) { selected=null }
        else DeviceApproval(console,activity,action) { selected=null }
    }
    HorizontalDivider()
}
