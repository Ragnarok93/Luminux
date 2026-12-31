// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.SystemClock
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.SecureFlagPolicy
import kotlinx.coroutines.*

internal object AndroidBrowser {
    data class Choice(val component:ComponentName,val label:String)

    // Never resolve the provider URL implicitly. Otherwise an installed
    // provider app can take the login instead of returning to the Linux tool.
    fun probe()=Intent(Intent.ACTION_VIEW,Uri.parse("https://browser.invalid/"))
        .addCategory(Intent.CATEGORY_BROWSABLE)

    @Suppress("DEPRECATION")
    fun installed(pm:PackageManager):List<Choice> {
        val flags=PackageManager.MATCH_DEFAULT_ONLY or PackageManager.GET_RESOLVED_FILTER
        val preferred=pm.resolveActivity(probe(),flags)?.activityInfo?.packageName
        return pm.queryIntentActivities(probe(),flags).mapNotNull { result ->
            val info=result.activityInfo ?: return@mapNotNull null
            val filter=result.filter ?: return@mapNotNull null
            if(!info.enabled || !info.exported || !info.permission.isNullOrEmpty() ||
                filter.countDataAuthorities()!=0 || filter.countDataPaths()!=0) return@mapNotNull null
            val title=result.loadLabel(pm).toString().filterNot { it.isISOControl() || it.category==CharCategory.FORMAT }
                .trim().take(44).ifEmpty { info.packageName }
            Choice(ComponentName(info.packageName,info.name),title)
        }.distinctBy { it.component.packageName }.sortedByDescending { it.component.packageName==preferred }
    }

    fun intent(request:CutefishRequest,component:ComponentName):Intent {
        val view=when(request) {
            is CutefishRequest.Chat -> request.intent()
            is BrowserAuth -> Intent(Intent.ACTION_VIEW,Uri.parse(request.url)).addCategory(Intent.CATEGORY_BROWSABLE)
            else -> throw IllegalArgumentException("Unsupported browser request")
        }
        return view.setComponent(component)
    }
}

@Composable
internal fun BrowserPrompt(activity:MainActivity,console:Console,request:CutefishRequest,dismiss:()->Unit) {
    val auth=request as? BrowserAuth
    val chat=request as? CutefishRequest.Chat
    if(auth==null && chat==null) return
    val expires=remember(request) { SystemClock.elapsedRealtime()+120_000L }
    var ready by remember(request) { mutableStateOf(false) }
    var expired by remember(request) { mutableStateOf(false) }
    var browsers by remember(request) { mutableStateOf(emptyList<AndroidBrowser.Choice>()) }
    var selected by remember(request) { mutableStateOf<AndroidBrowser.Choice?>(null) }
    var failed by remember(request) { mutableStateOf(false) }
    LaunchedEffect(request) {
        browsers=withContext(Dispatchers.IO) {
            runCatching { AndroidBrowser.installed(activity.packageManager) }.getOrDefault(emptyList())
        }
        selected=browsers.firstOrNull()
        delay(450)
        ready=true
        delay((expires-SystemClock.elapsedRealtime()).coerceAtLeast(0L))
        expired=true
    }
    AlertDialog(onDismissRequest=dismiss,properties=DialogProperties(securePolicy=SecureFlagPolicy.SecureOn),
        title={ Text(if(auth!=null) "Sign in with ${auth.label}?" else "Open ${chat?.label} on Android?") },
        text={
            Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(8.dp)) {
                if(auth!=null) {
                    Text(auth.host,style=MaterialTheme.typography.titleMedium)
                    Text("Only continue if you started this sign-in in Linux. Check the app and permissions on the provider’s page.")
                    Text(when {
                        auth.flow=="Local launch" -> "This one-time link comes from a Linux service on port ${auth.port}. Continue only if you opened Freebuff. Check that you reach freebuff.com before signing in."
                        auth.port!=null -> "Leave the Linux app running. The browser should return to a local listener on port ${auth.port}. Switch back to Luminux after authorization."
                        auth.flow=="Device code" -> "Enter only the code shown by your own tool, then return to Luminux."
                        else -> "Return to the Linux tool that requested the sign-in to finish it."
                    })
                } else Text("Open ${chat?.url} in a browser. Signing in to the website won’t sign in a separate desktop app.")
                when {
                    expired -> Text("This request expired. Start sign-in again in Linux.")
                    !ready -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    browsers.isEmpty() -> Text("No Android web browser is available. Install or enable a browser, then try again.")
                    else -> {
                        for(choice in browsers) {
                            FilterChip(selected==choice,{ selected=choice; failed=false },{ Text(choice.label) })
                        }
                        selected?.let { Text(it.component.packageName,style=MaterialTheme.typography.bodySmall) }
                        if(failed) Text("This browser could not open. Try another browser.")
                    }
                }
            }
        },
        confirmButton={ Button({
            val choice=selected ?: return@Button
            if(!canUseControls(console,activity) || console.cutefishInbox?.pending!==request ||
                Sessions.opening || SystemClock.elapsedRealtime()>=expires) {
                dismiss()
                return@Button
            }
            if(runCatching { activity.startActivity(AndroidBrowser.intent(request,choice.component)) }.isSuccess)
                dismiss()
            else failed=true
        },enabled=ready && !expired && selected!=null && !Sessions.opening) { Text("Open browser") } },
        dismissButton={ TextButton(dismiss) { Text("Cancel") } })
}
