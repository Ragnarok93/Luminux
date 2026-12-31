// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.annotation.SuppressLint
import android.os.Message
import android.view.View
import android.webkit.*
import android.widget.FrameLayout
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.webkit.ProfileStore
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.io.ByteArrayInputStream
import java.util.UUID

// Never share a browser profile, cookies or storage between Linux sessions.
// A WebView implementation can postpone profile deletion until process exit.
private const val PREFIX="luminux-t3-"
private val liveProfiles=mutableSetOf<String>()

private fun discardProfile(name:String) {
    liveProfiles.remove(name)
    if(WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE))
        runCatching { ProfileStore.getInstance().deleteProfile(name) }
}

private class LocalClient(val request:CutefishRequest.T3,val external:(String)->Unit,val failed:()->Unit):WebViewClient() {
    override fun shouldOverrideUrlLoading(view:WebView,load:WebResourceRequest):Boolean {
        val url=load.url.toString()
        if(request.allows(url)) return false
        // Never use the local WebView as an identity provider. Even a
        // top-level navigation needs validation and a fresh confirmation.
        if(load.isForMainFrame && load.method=="GET") external(url)
        return true
    }

    override fun shouldInterceptRequest(view:WebView,load:WebResourceRequest):WebResourceResponse? {
        if(request.allows(load.url.toString())) return null
        return WebResourceResponse("text/plain","UTF-8",403,"Blocked",emptyMap(),ByteArrayInputStream(byteArrayOf()))
    }

    override fun onReceivedError(view:WebView,load:WebResourceRequest,error:WebResourceError) {
        if(load.isForMainFrame) failed()
    }

    override fun onRenderProcessGone(view:WebView,detail:RenderProcessGoneDetail):Boolean {
        failed()
        return true
    }
}

@SuppressLint("SetJavaScriptEnabled") // Required for T3. No native bridge or file access.
private fun openLocal(frame:FrameLayout,request:CutefishRequest.T3,name:String,external:(String)->Unit,failed:()->Unit) {
    if(!WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) {
        failed()
        return
    }
    val store=ProfileStore.getInstance()
    store.allProfileNames.filter { it.startsWith(PREFIX) && it !in liveProfiles }.forEach(::discardProfile)
    val browser=WebView(frame.context)
    try {
        liveProfiles.add(name)
        WebViewCompat.setProfile(browser,name)
        browser.isSaveEnabled=false
        browser.isSaveFromParentEnabled=false
        browser.importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        browser.settings.apply {
            allowFileAccess=false
            allowContentAccess=false
            javaScriptCanOpenWindowsAutomatically=false
            cacheMode=WebSettings.LOAD_NO_CACHE
            setGeolocationEnabled(false)
            domStorageEnabled=true
            javaScriptEnabled=true
        }
        browser.webChromeClient=object:WebChromeClient() {
            override fun onConsoleMessage(message:ConsoleMessage)=true
            override fun onCreateWindow(view:WebView,isDialog:Boolean,isUserGesture:Boolean,resultMsg:Message)=false
        }
        browser.webViewClient=LocalClient(request,external,failed)
        frame.addView(browser)
        browser.loadUrl(request.url)
    } catch(error:Exception) {
        frame.removeView(browser)
        browser.destroy()
        throw error
    }
}

@Composable
internal fun T3Window(request:CutefishRequest.T3,authorize:(BrowserAuth)->Boolean,close:()->Unit) {
    val name=remember(request) { PREFIX+UUID.randomUUID() }
    var failed by remember(request) { mutableStateOf(false) }
    var blocked by remember(request) { mutableStateOf(false) }
    val currentAuthorize by rememberUpdatedState(authorize)
    Dialog(onDismissRequest=close,properties=DialogProperties(
        usePlatformDefaultWidth=false,dismissOnClickOutside=false)) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.safeDrawingPadding().imePadding()) {
                Row(Modifier.fillMaxWidth().padding(horizontal=16.dp),verticalAlignment=Alignment.CenterVertically) {
                    Text("T3 Code",Modifier.weight(1f),style=MaterialTheme.typography.titleMedium)
                    TextButton(onClick=close) { Text("Back to desktop") }
                }
                if(blocked) Text("This link can’t open in T3. Use the provider’s device code or sign in from its tool in Cutefish.",
                    Modifier.padding(horizontal=16.dp,vertical=6.dp))
                if(failed) {
                    Text("Couldn’t open the local workspace. Check that T3 Code is running and Android System WebView is up to date. Return to the desktop and choose Open in Luminux to try again or copy a fresh pairing link for a trusted browser.",
                        Modifier.padding(16.dp))
                } else {
                    AndroidView(factory={ context ->
                        FrameLayout(context).also { frame ->
                            runCatching { openLocal(frame,request,name,{ address ->
                                blocked=BrowserAuth.parse(address)?.let(currentAuthorize)!=true
                            }) { failed=true } }
                                .onFailure { failed=true }
                        }
                    },modifier=Modifier.fillMaxSize(),onRelease={ frame ->
                        val browser=frame.getChildAt(0) as? WebView
                        frame.removeAllViews()
                        browser?.destroy()
                        runCatching { discardProfile(name) }
                    })
                }
            }
        }
    }
}
