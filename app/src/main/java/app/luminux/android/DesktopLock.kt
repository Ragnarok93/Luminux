// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.provider.Settings
import android.view.WindowManager
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.delay

/** Held by the live console, independent of any phone or monitor surface. */
internal class DesktopLock(private val now:()->Long=System::nanoTime) {
    var prompt by mutableStateOf<Any?>(null)
        private set
    val pending get()=prompt!=null
    var locked by mutableStateOf(false)
        private set
    private var attempt:Any? by mutableStateOf(null)
    val busy get()=attempt!=null
    @Volatile private var marker:AtomicBoolean?=null
    @Volatile private var dismissedAt:Long?=null

    // A session marker is meaningful only while the foreground desktop is
    // interactive. Claim on the observer thread before posting to the UI.
    fun arm() { if(!pending && !locked) marker=AtomicBoolean() }
    fun disarm() { marker=null }
    fun claim():Any? {
        val ticket=marker ?: return null
        dismissedAt?.let { if(now()-it<700_000_000L) return null }
        return ticket.takeIf { it.compareAndSet(false,true) }
    }

    fun receive(ticket:Any) {
        if(ticket===marker) request()
    }

    // A deliberate Android action never waits for the guest cooldown.
    fun request() {
        disarm()
        if(!pending && !locked) prompt=Any()
    }

    fun dismiss(request:Any) {
        if(request!==prompt) return
        dismissedAt=now()
        prompt=null
    }

    fun pause() {
        disarm()
        prompt=null
    }

    fun confirm(request:Any,available:Boolean) {
        if(request!==prompt) return
        if(available) locked=true
        dismiss(request)
    }

    fun begin():Any? {
        if(!locked || busy) return null
        return Any().also { attempt=it }
    }

    fun complete(ticket:Any,accepted:Boolean) {
        if(attempt!==ticket) return
        attempt=null
        if(accepted) locked=false
    }

    fun cancel() { attempt=null }
}

// Credentials are collected and checked only by Android. No authentication
// result is ever accepted from the guest or from a session marker.
@Suppress("DEPRECATION")
private fun credentialIntent(activity:Activity):Intent? =
    activity.getSystemService(KeyguardManager::class.java)?.createConfirmDeviceCredentialIntent(
        "Unlock Luminux desktop","Use your Android screen lock to resume this desktop.")

private fun available(activity:Activity):Boolean = runCatching {
    if(activity.getSystemService(KeyguardManager::class.java)?.isDeviceSecure!=true) false
    else if(Build.VERSION.SDK_INT>=30)
        activity.getSystemService(BiometricManager::class.java)
            ?.canAuthenticate(BiometricManager.Authenticators.DEVICE_CREDENTIAL)==BiometricManager.BIOMETRIC_SUCCESS
    else credentialIntent(activity)!=null
}.getOrDefault(false)

@Composable
internal fun LockDesktopPrompt(console:Console,request:Any) {
    val activity=LocalActivity.current as? MainActivity ?: return
    if(!activity.resumed) return
    val gate=console.desktopLock
    val ready=remember(activity,activity.resumeEpoch) { available(activity) }
    var enabled by remember(request) { mutableStateOf(false) }
    LaunchedEffect(request) { delay(450); enabled=true }
    fun dismiss() { gate.dismiss(request) }
    AlertDialog(
        onDismissRequest=::dismiss,
        title={ Text(if(ready) "Lock this desktop?" else "Android screen lock required") },
        text={ Text(if(ready) "Hide this desktop on both screens. Your apps will keep running. Use your Android PIN, pattern or password to resume. This locks only this desktop view."
                    else "Set up a PIN, pattern or password in Android and try again. Your Linux desktop is still open.") },
        confirmButton={ Button({
            if(!activity.resumed || gate.prompt!==request || Sessions.visible!==console || console.exit!=null ||
                    console.ending || console.confirmEnd) return@Button
            if(ready && available(activity)) {
                console.desktop?.textTap?.cancel()
                gate.confirm(request,true)
            } else {
                dismiss()
                if(ready) Toast.makeText(activity,"Screen lock unavailable. Desktop remains open.",Toast.LENGTH_LONG).show()
                else runCatching { activity.startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS)) }
                    .onFailure { Toast.makeText(activity,"Open Android Settings to set up a screen lock.",Toast.LENGTH_LONG).show() }
            }
        },enabled=enabled) { Text(if(ready) "Lock desktop" else "Open settings") } },
        dismissButton={ TextButton(::dismiss) { Text("Cancel") } }
    )
}

@androidx.annotation.RequiresApi(30)
private fun authenticate(activity:Activity,signal:CancellationSignal,finish:(Boolean)->Unit) {
    BiometricPrompt.Builder(activity)
        .setTitle("Unlock Luminux desktop")
        .setAllowedAuthenticators(BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        .build()
        .authenticate(signal,activity.mainExecutor,object:BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result:BiometricPrompt.AuthenticationResult) {
                finish(result.authenticationType==BiometricPrompt.AUTHENTICATION_RESULT_TYPE_DEVICE_CREDENTIAL)
            }
            override fun onAuthenticationError(code:Int,message:CharSequence) { finish(false) }
        })
}

@Composable
internal fun LockedWorkspace(console:Console) {
    val activity=LocalActivity.current as? MainActivity ?: return
    val gate=console.desktopLock
    var signal by remember { mutableStateOf<CancellationSignal?>(null) }
    var legacyTicket by remember { mutableStateOf<Any?>(null) }
    val legacy=rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        legacyTicket?.let { gate.complete(it,result.resultCode==Activity.RESULT_OK) }
        legacyTicket=null
    }
    DisposableEffect(gate,activity) {
        val secure=WindowManager.LayoutParams.FLAG_SECURE
        val added=activity.window.attributes.flags and secure==0
        if(added) activity.window.addFlags(secure)
        onDispose {
            gate.cancel()
            signal?.cancel()
            if(added) activity.window.clearFlags(secure)
        }
    }
    fun leave() {
        if(console.exit!=null) Sessions.live.remove(console.item.folder)
        Sessions.visible=null
    }
    BackHandler { leave() }
    Surface(Modifier.fillMaxSize()) {
        Box(Modifier.safeDrawingPadding().padding(24.dp),contentAlignment=Alignment.Center) {
            Column(Modifier.verticalScroll(rememberScrollState()),horizontalAlignment=Alignment.CenterHorizontally,
                verticalArrangement=Arrangement.spacedBy(12.dp)) {
                Text("Desktop locked",style=MaterialTheme.typography.headlineMedium)
                Text("Verify your Android screen lock to resume.")
                Button({
                    val ticket=gate.begin() ?: return@Button
                    runCatching {
                        check(available(activity))
                        if(Build.VERSION.SDK_INT>=30) {
                            val request=CancellationSignal()
                            signal=request
                            authenticate(activity,request) { gate.complete(ticket,it) }
                        } else {
                            legacyTicket=ticket
                            legacy.launch(checkNotNull(credentialIntent(activity)))
                        }
                    }.onFailure {
                        gate.complete(ticket,false)
                        Toast.makeText(activity,"Android authentication unavailable. Check screen lock settings and retry.",Toast.LENGTH_LONG).show()
                    }
                },enabled=activity.resumed && !gate.busy) { Text("Unlock desktop") }
                TextButton(::leave) { Text(if(console.exit==null) "Return to desktops" else "Close session") }
                if(console.exit==null) TextButton({ console.confirmEnd=true }) { Text("End session") }
            }
        }
    }
}
