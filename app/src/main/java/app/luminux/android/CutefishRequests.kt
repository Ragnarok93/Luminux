// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.os.Handler
import androidx.activity.compose.LocalActivity
import androidx.compose.runtime.*
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.BasicFileAttributes
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private const val DEB_FILE_PREFIX="debfile-"
internal const val DEB_FILE_INSTALL="install-$DEB_FILE_PREFIX"

// Background services only. In particular, old desktop launchers cannot
// request an Activity, a WebView, a permission dialog or a host chooser.
// Never read a URL, credentials, shell command or arguments from a marker.
internal sealed interface CutefishRequest {
    class Kvm(val system:Boolean=false,val render:Boolean=true):CutefishRequest
    sealed interface PackageAction:CutefishRequest { val operation:String }
    data class Install(val name:String):PackageAction { override val operation="install-$name" }
    enum class Maintenance(override val operation:String):PackageAction {
        DARLING("darling"), CHECK("check"), UPDATE("update"), ENABLE("auto-on"), DISABLE("auto-off")
    }

    companion object {
        private val binaryName=Regex("[a-z0-9][a-z0-9.+-]{0,78}[a-z0-9]")
        private val localDebName=Regex("${DEB_FILE_PREFIX}[0-9a-f]{64}")
        fun valid(name:String)=if(name.startsWith(DEB_FILE_PREFIX)) localDebName.matches(name)
            else binaryName.matches(name)

        fun parse(filename:String,catalog:Boolean,kvm:Boolean=false):CutefishRequest? {
            if(!catalog) return null
            if(filename.startsWith("luminux-control-"))
                return DeviceAction.entries.firstOrNull { it.repeatable && filename=="luminux-control-${it.token}.request" }
            if(filename=="luminux-kvm.request") return if(kvm) Kvm() else null
            if(filename=="luminux-kvm-system.request") return if(kvm) Kvm(true,false) else null
            if(filename=="luminux-kvm-render.request") return if(kvm) Kvm(true,true) else null
            if(filename=="luminux-install-luminux-kvm.request" && !kvm) return null
            Maintenance.entries.firstOrNull { filename=="luminux-store-${it.operation}.request" }?.let { return it }
            if(!filename.startsWith("luminux-install-") || !filename.endsWith(".request")) return null
            val name=filename.removePrefix("luminux-install-").removeSuffix(".request")
            return if(valid(name)) Install(name) else null
        }
    }
}

// One foreground ticket per request. A queued event cannot survive a pause,
// an overlapping request or a change to another installation.
internal class CutefishInbox(private val directory:File,private val catalog:Boolean,private val kvm:Boolean=false) {
    @Volatile private var token:AtomicBoolean?=null
    var pending by mutableStateOf<CutefishRequest?>(null)
        private set

    fun arm() { if(pending==null) token=AtomicBoolean() }
    fun clear() { token=null; pending=null }

    internal fun readMarker(filename:String):CutefishRequest? {
        val request=CutefishRequest.parse(filename,catalog,kvm) ?: return null
        val attributes=runCatching {
            Files.readAttributes(File(directory,filename).toPath(),BasicFileAttributes::class.java,NOFOLLOW_LINKS)
        }.getOrNull() ?: return null
        return request.takeIf { attributes.isRegularFile && attributes.size()==0L }
    }

    fun offer(filename:String,main:Handler) {
        val current=token ?: return
        if(current.get()) return
        val request=readMarker(filename) ?: return
        if(current.compareAndSet(false,true)) main.post {
            if(token===current) {
                token=null
                pending=request
            }
        }
    }
}

// This effect never displays UI. Desktop launch grants scoped access to
// background services. The desktop owns its own confirmations and errors.
@Composable
internal fun CutefishServices(console:Console) {
    val inbox=console.cutefishInbox ?: return
    val activity=LocalActivity.current as? MainActivity ?: return
    if(!console.desktopServices || !canUseControls(console,activity)) return
    DisposableEffect(inbox,activity.resumeEpoch) {
        inbox.arm()
        onDispose { inbox.clear() }
    }
    val request=inbox.pending ?: return
    LaunchedEffect(inbox,request) {
        if(inbox.pending!==request || !canUseControls(console,activity)) return@LaunchedEffect
        when(request) {
            is CutefishRequest.Kvm -> console.kvm?.start(request)
            is CutefishRequest.PackageAction -> console.performStoreAction(request)
            is DeviceAction -> {
                val access=console.deviceAccess
                val result=if(!request.repeatable || !access.allows(request)) "Desktop controls are off."
                    else try {
                        withContext(Dispatchers.IO) { HostPreferences.apply(activity,request.token) }
                    } catch(error:CancellationException) { throw error }
                    catch(_:Exception) { "Change unavailable on this device" }
                if(inbox.pending===request) access.report(result)
            }
        }
        if(inbox.pending===request) {
            inbox.clear()
            inbox.arm()
        }
    }
}
