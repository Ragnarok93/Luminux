// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.Activity
import android.content.pm.PackageManager
import android.net.Ikev2VpnProfile
import android.net.VpnManager
import android.net.VpnProfileState
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.RequiresApi
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*

// Body of the secure Android connection sheet. The desktop can ask to show
// this sheet only. Configuration, consent and VPN control stay in Android.
@Composable
internal fun DeviceVpn(activity:MainActivity) {
    if(Build.VERSION.SDK_INT<30 ||
        !activity.packageManager.hasSystemFeature(PackageManager.FEATURE_IPSEC_TUNNELS)) {
        Text("Luminux VPN profiles need Android 11 or later with IPsec tunnel support.")
        return
    }
    val manager=activity.getSystemService(VpnManager::class.java)
    if(manager==null) Text("Android VPN management is unavailable on this device.")
    else VpnProfileControls(activity,manager)
}

private enum class VpnChange(val label:String,val warning:String) {
    SAVE("Save profile","This replaces any existing Luminux VPN profile. Android stores the profile and credentials, even if you decline permission to connect."),
    START("Connect","This may disconnect another VPN and route traffic from other Android apps through this server. The connection can continue after Linux closes."),
    STOP("Disconnect","Other apps using this VPN may lose protection or connectivity."),
    DELETE("Delete profile","This disconnects the Luminux VPN and removes its saved profile and credentials from Android.")
}

@RequiresApi(30)
private fun connectionState(manager:VpnManager):String {
    if(Build.VERSION.SDK_INT<33) return "Android does not report individual profile status here."
    return when(manager.provisionedVpnProfileState?.state) {
        VpnProfileState.STATE_CONNECTING -> "Connecting"
        VpnProfileState.STATE_CONNECTED -> "Connected"
        VpnProfileState.STATE_DISCONNECTED -> "Disconnected"
        VpnProfileState.STATE_FAILED -> "Connection failed"
        null -> "No active Luminux VPN"
        else -> "Status unavailable"
    }
}

@RequiresApi(30)
@Suppress("DEPRECATION") // Android 11 and 12 use startProvisionedVpnProfile.
private fun startProfile(manager:VpnManager) {
    if(Build.VERSION.SDK_INT>=33) manager.startProvisionedVpnProfileSession()
    else manager.startProvisionedVpnProfile()
}

@Composable
private fun VpnInput(title:String,value:String,secret:Boolean=false,change:(String)->Unit) {
    OutlinedTextField(value=value,onValueChange={ edited ->
        if(edited.length<=1024 && edited.none { it.isISOControl() }) change(edited)
    },label={Text(title)},singleLine=true,modifier=Modifier.fillMaxWidth(),
        visualTransformation=if(secret) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions=KeyboardOptions(autoCorrectEnabled=false,
            keyboardType=if(secret) KeyboardType.Password else KeyboardType.Ascii))
}

@RequiresApi(30)
@Composable
private fun VpnProfileControls(activity:MainActivity,manager:VpnManager) {
    val scope=rememberCoroutineScope()
    var status by remember { mutableStateOf("Checking connection") }
    var message by remember { mutableStateOf("") }
    var pending by remember { mutableStateOf<VpnChange?>(null) }
    var editing by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    // Deliberately not saveable. Do not copy input into logs, preferences,
    // the status exchange, or Android's saved instance state.
    var host by remember { mutableStateOf("") }
    var identity by remember { mutableStateOf("") }
    var user by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    fun clearForm() {
        host=""
        identity=""
        user=""
        password=""
        editing=false
        pending=null
    }
    val consent=rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        busy=false
        message=if(it.resultCode==Activity.RESULT_OK) "Profile saved. Choose Connect to start."
            else "Connection permission declined. You can delete the stored profile below."
    }
    LaunchedEffect(activity.resumed,busy) {
        if(!activity.resumed) { clearForm(); return@LaunchedEffect }
        if(busy) return@LaunchedEffect
        do {
            status=withContext(Dispatchers.IO) {
                runCatching { connectionState(manager) }.getOrDefault("Status unavailable")
            }
            delay(3000)
        } while(isActive && Build.VERSION.SDK_INT>=33)
    }

    fun confirm(change:VpnChange) {
        if(busy || !activity.resumed || pending!=change) return
        pending=null
        val profile=if(change==VpnChange.SAVE) {
            // A null root CA selects Android's system trust store.
            try {
                Ikev2VpnProfile.Builder(host.trim(),identity.trim())
                    .setAuthUsernamePassword(user,password,null).build()
            } catch(_:Exception) {
                message="Check the server, identity and login details."
                return
            } finally { password="" }
        } else null
        clearForm()
        busy=true
        message="Waiting for Android"
        scope.launch {
            var awaitingConsent=false
            try {
                val request=withContext(Dispatchers.IO) {
                    ensureActive()
                    when(change) {
                        VpnChange.SAVE -> manager.provisionVpnProfile(checkNotNull(profile))
                        VpnChange.START -> { startProfile(manager); null }
                        VpnChange.STOP -> { manager.stopProvisionedVpnProfile(); null }
                        VpnChange.DELETE -> { manager.deleteProvisionedVpnProfile(); null }
                    }
                }
                message=when(change) {
                    VpnChange.SAVE -> when {
                        request==null -> "Profile saved. Choose Connect to start."
                        !activity.resumed -> "Profile saved. Save again to request permission."
                        else -> {
                            consent.launch(request)
                            awaitingConsent=true
                            "Approve the connection in Android."
                        }
                    }
                    VpnChange.START -> "Connection requested."
                    VpnChange.STOP -> "Disconnect requested."
                    VpnChange.DELETE -> "Luminux profile removed."
                }
            } catch(cancel:CancellationException) {
                throw cancel
            } catch(_:Exception) {
                message="Android could not complete this request. Check the profile and VPN permissions."
            } finally { if(!awaitingConsent) busy=false }
        }
    }

    val button=Modifier.fillMaxWidth().heightIn(min=48.dp)
    Text("Luminux IKEv2",style=MaterialTheme.typography.titleMedium)
    Text(status)
    if(message.isNotEmpty()) Text(message,style=MaterialTheme.typography.bodyMedium)
    val choice=pending
    when {
        busy -> LinearProgressIndicator(Modifier.fillMaxWidth())
        choice!=null -> {
            Text(choice.warning)
            Button({ confirm(choice) },button,enabled=activity.resumed) { Text(choice.label) }
            OutlinedButton({pending=null},button) { Text("Back") }
        }
        editing -> {
            Text("Use your provider’s IKEv2 EAP-MSCHAPv2 settings. Android verifies the server certificate using its system trust store.")
            VpnInput("Server hostname or IP",host) {host=it}
            VpnInput("IKE identity",identity) {identity=it}
            VpnInput("Username",user) {user=it}
            VpnInput("Password",password,true) {password=it}
            Button({pending=VpnChange.SAVE},button,enabled=host.isNotBlank() && host.none {it.isWhitespace()} &&
                identity.isNotBlank() && user.isNotBlank() && password.isNotEmpty()) { Text("Review profile") }
            OutlinedButton({clearForm()},button) { Text("Cancel setup") }
        }
        else -> {
            Text("These controls manage the single VPN profile saved by Luminux. Manage other VPNs in their own apps.")
            Button({message=""; editing=true},button) { Text("Set up IKEv2") }
            for(change in listOf(VpnChange.START,VpnChange.STOP,VpnChange.DELETE)) {
                OutlinedButton({message=""; pending=change},button) { Text(change.label) }
            }
        }
    }
}
