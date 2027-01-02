// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.wifi.WifiManager
import android.net.wifi.WifiNetworkSuggestion
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.RequiresApi
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import kotlinx.coroutines.*

@Composable
internal fun ConnectionDialog(activity:MainActivity,action:DeviceAction,console:Console,dismiss:()->Unit) {
    // Window contents and OS permissions stay in Luminux. No network names,
    // credentials, pairing IDs or VPN configuration go to the guest.
    var ready by remember(action) { mutableStateOf(false) }
    LaunchedEffect(action) { delay(450); ready=true }
    AlertDialog(onDismissRequest=dismiss,
        properties=DialogProperties(securePolicy=SecureFlagPolicy.SecureOn),
        title={Text(action.title)}, text={
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                verticalArrangement=Arrangement.spacedBy(10.dp)) {
                if(!ready) LinearProgressIndicator(Modifier.fillMaxWidth())
                else when(action) {
                    DeviceAction.WIFI -> if(Build.VERSION.SDK_INT>=30) WifiNetworks(activity)
                        else Text("Adding networks here needs Android 11. Use the Android settings button for this device.")
                    DeviceAction.BLUETOOTH -> NearbyDevices(activity)
                    DeviceAction.VPN -> DeviceVpn(activity)
                    DeviceAction.OUTPUT -> DesktopOutputs(console.media)
                    DeviceAction.RATES -> DisplayOptions(console.desktop)
                    DeviceAction.INPUT -> KeyboardOptionsPanel(activity)
                    DeviceAction.POINTER -> PointerControls(activity,console)
                    else -> Unit
                }
            }
        },confirmButton={TextButton(dismiss) { Text("Done") }})
}

@Composable
private fun DesktopOutputs(media:DesktopMedia?) {
    if(media==null || !media.audioEnabled) {
        Text("Enable desktop audio when you start the desktop.")
        return
    }
    val outputs by produceState<List<android.media.AudioDeviceInfo>>(emptyList(),media) {
        while(isActive) { value=withContext(Dispatchers.IO) { media.outputs() }; delay(2500) }
    }
    val selected=media.preferredOutput
    Text("Choose an output for Linux audio in this session. Android may override this choice.")
    FilterChip(selected==null,{ media.preferredOutput=null },{Text("Android default")})
    for((index,device) in outputs.withIndex()) {
        FilterChip(selected?.id==device.id,{media.preferredOutput=device},{
            Text("${index+1}. ${outputLabel(device.type)} · "+device.productName.toString().take(50))
        })
    }
    if(selected!=null && outputs.none { it.id==selected.id }) Text("The selected output is disconnected.")
    media.routeMessage?.let { Text(it) }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DisplayOptions(link:DesktopLink?) {
    if(link==null) return
    val summary by produceState(link.rateSummary(),link) {
        while(isActive) { delay(1000); value=link.rateSummary() }
    }
    Text(summary)
    Text("Limit desktop frames per second. Auto follows the fastest active display.")
    val maximum=streamTarget(link.mainRates,link.externalRates,0)
    FlowRow(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
        for(hz in listOf(0,60,90,120)) FilterChip(link.fpsLimit==hz,{link.fpsLimit=hz},
            {Text(if(hz==0) "Auto" else "$hz")},enabled=hz<=maximum)
    }
    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceBetween) {
        Text("Show desktop FPS",Modifier.padding(top=12.dp))
        Switch(link.showRate,{link.showRate=it})
    }
    DesktopControlsPanel(link)
}

internal enum class WifiSecurity(val label:String) {
    WPA2("WPA2"), WPA3("WPA3"), OPEN("Open"), OWE("Enhanced open"), OTHER("Use Android")
}

internal fun wifiSecurity(capabilities:String):WifiSecurity=when {
    listOf("EAP","WEP","WAPI","DPP","PASSPOINT").any { it in capabilities } -> WifiSecurity.OTHER
    "SAE" in capabilities -> WifiSecurity.WPA3
    "PSK" in capabilities -> WifiSecurity.WPA2
    "OWE" in capabilities -> WifiSecurity.OWE
    "RSN" in capabilities || "WPA" in capabilities -> WifiSecurity.OTHER
    "ESS" in capabilities -> WifiSecurity.OPEN
    else -> WifiSecurity.OTHER
}

@RequiresApi(30)
@Composable
@Suppress("DEPRECATION") // Scans are explicit and may return OS-cached results.
private fun WifiNetworks(activity:MainActivity) {
    val app=activity.applicationContext
    val wifi=remember(app) { app.getSystemService(WifiManager::class.java) }
    if(wifi==null) { Text("Wi-Fi is unavailable."); return }
    val scope=rememberCoroutineScope()
    var results by remember { mutableStateOf(emptyList<Pair<String,WifiSecurity>>()) }
    var message by remember { mutableStateOf("") }
    var scanning by remember { mutableStateOf(false) }
    var ssid by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var security by remember { mutableStateOf(WifiSecurity.WPA2) }
    val permission=Manifest.permission.ACCESS_FINE_LOCATION
    fun granted()=activity.checkSelfPermission(permission)==PackageManager.PERMISSION_GRANTED
    LaunchedEffect(activity.resumed,activity.resumeEpoch) {
        if(!activity.resumed || !granted()) {
            password=""
            results=emptyList()
        }
    }
    @SuppressLint("MissingPermission")
    fun scan() {
        if(!granted()) { message="Precise location access is needed to list Wi-Fi networks."; return }
        if(scanning) return
        scanning=true
        scope.launch {
            try {
                if(app.getSystemService(LocationManager::class.java)?.isLocationEnabled!=true) {
                    message="Turn on Android Location to scan, or enter the network manually."
                    return@launch
                }
                if(!wifi.isWifiEnabled) { message="Turn on Wi-Fi first."; return@launch }
                val refreshing=withContext(Dispatchers.IO) { wifi.startScan() }
                if(refreshing) delay(3000)
                if(!activity.resumed || !granted()) return@launch
                results=withContext(Dispatchers.IO) {
                    wifi.scanResults.sortedByDescending { it.level }.mapNotNull {
                        val name=it.SSID ?: return@mapNotNull null
                        if(name.isBlank() || name.any { ch -> ch.isISOControl() || ch.category==CharCategory.FORMAT }) null
                        else name to wifiSecurity(it.capabilities.orEmpty())
                    }.distinct().take(24)
                }
                message=if(results.isEmpty()) "No networks reported. You can enter the network name below."
                    else "Latest Android scan. Results may be cached."
            } catch(e:CancellationException) { throw e }
            catch(_:Exception) { message="Scan unavailable. You can enter the network manually." }
            finally { scanning=false }
        }
    }
    val location=rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if(granted()) scan() else message="No location access. Enter the network manually."
    }
    val save=rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val code=result.data?.getIntegerArrayListExtra(Settings.EXTRA_WIFI_NETWORK_RESULT_LIST)?.firstOrNull()
        message=when {
            result.resultCode!=Activity.RESULT_OK -> "Network save canceled."
            code==Settings.ADD_WIFI_RESULT_SUCCESS -> "Saved. Android chooses when to connect."
            code==Settings.ADD_WIFI_RESULT_ALREADY_EXISTS -> "Already saved on your phone."
            else -> "Android could not confirm the save."
        }
    }
    Text("Enter a personal network or scan nearby. Android requires precise location for scans. Network details stay outside Linux.")
    OutlinedButton({
        if(granted()) scan()
        else location.launch(arrayOf(Manifest.permission.ACCESS_COARSE_LOCATION, permission))
    }, enabled=activity.resumed && !scanning) { Text(if(scanning) "Scanning…" else "Scan for networks") }
    if(message.isNotBlank()) Text(message,color=MaterialTheme.colorScheme.primary)
    OutlinedTextField(ssid,{ssid=it},Modifier.fillMaxWidth(),singleLine=true,label={Text("Network name")})
    Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(6.dp)) {
        for(type in WifiSecurity.entries.filter { it!=WifiSecurity.OTHER }) {
            FilterChip(security==type,{security=type;password=""},{Text(type.label)})
        }
    }
    val locked=security==WifiSecurity.WPA2 || security==WifiSecurity.WPA3
    if(locked) OutlinedTextField(password,{password=it},Modifier.fillMaxWidth(),singleLine=true,
        keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Password),visualTransformation=PasswordVisualTransformation(),
        label={Text("Wi-Fi password")})
    if(security==WifiSecurity.OPEN) Text("This network has no Wi-Fi encryption.")
    Button({
        try {
            val builder=WifiNetworkSuggestion.Builder().setSsid(ssid)
            when(security) {
                WifiSecurity.WPA2 -> builder.setWpa2Passphrase(password)
                WifiSecurity.WPA3 -> builder.setWpa3Passphrase(password)
                WifiSecurity.OWE -> builder.setIsEnhancedOpen(true)
                WifiSecurity.OPEN -> Unit
                WifiSecurity.OTHER -> return@Button
            }
            val intent=Intent(Settings.ACTION_WIFI_ADD_NETWORKS)
                .putParcelableArrayListExtra(Settings.EXTRA_WIFI_NETWORK_LIST,arrayListOf(builder.build()))
            password=""
            save.launch(intent)
        } catch(_:Exception) { message="Check the network details or use Android Wi-Fi settings." }
    },enabled=activity.resumed && ssid.toByteArray().size in 1..32 && ssid.isNotBlank() &&
        (!locked || password.isNotEmpty())) {Text("Review and save on Android")}
    for((name,type) in results) {
        TextButton({
            ssid=name
            security=type
            password=""
            results=emptyList()
            message="Review the network name and security before saving."
        },enabled=type!=WifiSecurity.OTHER) {Text("$name · ${type.label}")}
    }
}
