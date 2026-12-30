package app.luminux.android

import android.content.Intent
import android.os.Build
import android.os.Handler
import android.provider.Settings as AndroidSettings
import android.widget.Toast
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.BasicFileAttributes
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.delay

// Linux never supplies Android actions, extras or a command line. The only
// variable input is one literal Debian binary package name.
internal sealed interface CutefishRequest {
    enum class Panel(val token:String,val label:String,val settings:String):CutefishRequest {
        WIFI("wifi","Wi-Fi",AndroidSettings.ACTION_WIFI_SETTINGS),
        BLUETOOTH("bluetooth","Bluetooth",AndroidSettings.ACTION_BLUETOOTH_SETTINGS),
        NETWORK("network","Internet",AndroidSettings.ACTION_WIRELESS_SETTINGS),
        VPN("vpn","VPN",AndroidSettings.ACTION_VPN_SETTINGS),
        HOTSPOT("hotspot","network settings for Hotspot",AndroidSettings.ACTION_WIRELESS_SETTINGS),
        PRIVACY("privacy","Privacy",AndroidSettings.ACTION_PRIVACY_SETTINGS),
        SOUND("sound","Sound",AndroidSettings.ACTION_SOUND_SETTINGS),
        DISPLAY("display","Display",AndroidSettings.ACTION_DISPLAY_SETTINGS),
        DEVICE("device","Device information",AndroidSettings.ACTION_DEVICE_INFO_SETTINGS),
        POWER("power","Battery Saver",AndroidSettings.ACTION_BATTERY_SAVER_SETTINGS),
        SECURITY("security","Security",AndroidSettings.ACTION_SECURITY_SETTINGS),
        CLOCK("clock","Date and time",AndroidSettings.ACTION_DATE_SETTINGS),
        KEYBOARD("keyboard","Physical keyboard",AndroidSettings.ACTION_HARD_KEYBOARD_SETTINGS),
        IME("ime","On-screen keyboard",AndroidSettings.ACTION_INPUT_METHOD_SETTINGS),
        POINTER("pointer","Settings for the mouse or touchpad",AndroidSettings.ACTION_SETTINGS);

        fun actions()=buildList {
            if(Build.VERSION.SDK_INT>=29) when(this@Panel) {
                WIFI -> add(AndroidSettings.Panel.ACTION_WIFI)
                NETWORK -> add(AndroidSettings.Panel.ACTION_INTERNET_CONNECTIVITY)
                SOUND -> add(AndroidSettings.Panel.ACTION_VOLUME)
                else -> Unit
            }
            add(settings)
            if(settings!=AndroidSettings.ACTION_SETTINGS) add(AndroidSettings.ACTION_SETTINGS)
        }

        fun open(activity:MainActivity) {
            if(!activity.resumed) return
            // Manufacturers can omit a panel or restrict its use.
            for(action in actions()) {
                if(runCatching { activity.startActivity(Intent(action)) }.isSuccess) return
            }
            Toast.makeText(activity,"Open $label in Android Settings.",Toast.LENGTH_LONG).show()
        }
    }

    enum class Browser:CutefishRequest {
        DEFAULT, BRAVE;

        // Only Android can supply the activity. A guest cannot send a URL,
        // package name, profile, or intent extras through either marker.
        fun intents(lookup:(String)->Intent?):List<Intent> = buildList {
            if(this@Browser==BRAVE) {
                val component=runCatching { lookup("com.brave.browser")?.component }.getOrNull()
                if(component?.packageName=="com.brave.browser") {
                    add(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                        .setComponent(component).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                }
            }
            add(Intent.makeMainSelectorActivity(Intent.ACTION_MAIN,Intent.CATEGORY_APP_BROWSER)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }

        fun open(activity:MainActivity) {
            if(!activity.resumed) return
            for(intent in intents(activity.packageManager::getLaunchIntentForPackage)) {
                if(runCatching { activity.startActivity(intent) }.isSuccess) return
            }
            Toast.makeText(activity,"Couldn’t open an Android browser. Open one from your phone’s app list.",
                Toast.LENGTH_LONG).show()
        }
    }

    sealed interface PackageAction:CutefishRequest { val operation:String }
    data class Install(val name:String):PackageAction { override val operation="install-$name" }
    enum class Maintenance(override val operation:String):PackageAction {
        DARLING("darling"), CHECK("check"), UPDATE("update"), ENABLE("auto-on"), DISABLE("auto-off")
    }

    companion object {
        private val binaryName=Regex("[a-z0-9][a-z0-9.+-]{0,78}[a-z0-9]")
        fun valid(name:String)=binaryName.matches(name)

        fun parse(filename:String,catalog:Boolean):CutefishRequest? {
            if(filename=="luminux-browser.request") return Browser.DEFAULT
            if(filename=="luminux-brave.request") return Browser.BRAVE
            Panel.entries.firstOrNull { filename=="luminux-${it.token}.request" }?.let { return it }
            if(!catalog) return null
            Maintenance.entries.firstOrNull { filename=="luminux-store-${it.operation}.request" }?.let { return it }
            if(!filename.startsWith("luminux-install-") || !filename.endsWith(".request")) return null
            val name=filename.removePrefix("luminux-install-").removeSuffix(".request")
            return if(valid(name)) Install(name) else null
        }
    }
}

// Issue a fresh token whenever the visible desktop becomes interactive.
// An event already queued on the main looper cannot survive a pause, an
// overlapping request or a change to another installation.
internal class CutefishInbox(private val directory:File,private val catalog:Boolean) {
    @Volatile private var token:AtomicBoolean?=null
    var pending by mutableStateOf<CutefishRequest?>(null)
        private set

    fun arm() { if(pending==null) token=AtomicBoolean(false) }
    fun clear() { token=null; pending=null }

    internal fun readMarker(filename:String):CutefishRequest? {
        val request=CutefishRequest.parse(filename,catalog) ?: return null
        val attributes=runCatching {
            Files.readAttributes(File(directory,filename).toPath(),BasicFileAttributes::class.java,NOFOLLOW_LINKS)
        }.getOrNull() ?: return null
        return request.takeIf { attributes.isRegularFile && attributes.size()==0L }
    }

    // FileObserver thread. No guest file is read or followed.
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

@Composable
internal fun CutefishDeviceControls() {
    val activity=LocalActivity.current as? MainActivity ?: return
    Text("Android settings",style=MaterialTheme.typography.titleMedium)
    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
        for(panel in listOf(CutefishRequest.Panel.WIFI,CutefishRequest.Panel.BLUETOOTH))
            OutlinedButton({panel.open(activity)},Modifier.weight(1f).heightIn(min=48.dp),
                contentPadding=PaddingValues(horizontal=6.dp)) { Text(panel.label) }
    }
    HorizontalDivider()
}

@Composable
internal fun CutefishPrompt(console:Console) {
    val inbox=console.cutefishInbox ?: return
    val activity=LocalActivity.current as? MainActivity ?: return
    if(!activity.resumed || Sessions.visible!==console || console.desktop?.ready!=true ||
        console.exit!=null || console.ending || console.confirmEnd) return
    // A quick trip through a Settings panel may pause and resume between
    // Compose frames. Re-arm even if no frame observed resumed=false.
    DisposableEffect(inbox,activity.resumeEpoch) {
        inbox.arm()
        onDispose { inbox.clear() }
    }
    val request=inbox.pending ?: return
    fun dismiss() { inbox.clear(); inbox.arm() }
    val store=console.store
    if(request is CutefishRequest.PackageAction) {
        if(store==null || store.busy || request==CutefishRequest.Maintenance.CHECK) {
            LaunchedEffect(request) {
                if(store!=null && !store.busy && inbox.pending===request && activity.resumed)
                    console.performStoreAction(request)
                dismiss()
            }
            return
        }
        DisposableEffect(request) {
            store.prompt(request.operation)
            onDispose { store.cancelPrompt(request.operation) }
        }
    }
    // Never let a queued click on a Linux window approve a package operation.
    var canConfirm by remember(request) { mutableStateOf(false) }
    LaunchedEffect(request) { delay(450); canConfirm=true }
    AlertDialog(
        onDismissRequest=::dismiss,
        title={Text(when(request) {
            is CutefishRequest.Panel -> "Open Android ${request.label}?"
            is CutefishRequest.Browser -> if(request==CutefishRequest.Browser.BRAVE) "Open Brave on Android?" else "Open Android browser?"
            is CutefishRequest.Install -> when(request.name) {
                "cutefish-reef" -> "Install Reef?"
                "hangover-wine" -> "Install Windows Apps?"
                "luminux-coding-deps" -> "Install coding dependencies?"
                else -> "Install ${request.name}?"
            }
            CutefishRequest.Maintenance.DARLING -> "Set up experimental Darling?"
            CutefishRequest.Maintenance.UPDATE -> "Update packages?"
            CutefishRequest.Maintenance.ENABLE -> "Enable automatic updates?"
            CutefishRequest.Maintenance.DISABLE -> "Turn off automatic updates?"
            CutefishRequest.Maintenance.CHECK -> "Check for updates"
        })},
        text={Text(when(request) {
            is CutefishRequest.Panel ->
                "Cutefish asked to open ${request.label} on this device. Your desktop will keep running."
            is CutefishRequest.Browser ->
                (if(request==CutefishRequest.Browser.BRAVE) "If Brave is unavailable, Android will open your default browser instead. "
                else "You can use your phone’s browser separately. ")+
                "Your desktop will keep running. Luminux won’t send a web address."
            is CutefishRequest.Install -> if(request.name=="cutefish-reef")
                "Download the closed-source ARM64 Reef runtime, WebKit and Toolkit from Cutefish and dependencies from Debian in ${console.item.name}. Your desktop stays open. Scripts run in PRoot without Android root. Reef updates daily by default while Cutefish runs. Change this in session settings. Only open trusted Mac apps."
                else if(request.name=="luminux-coding-deps")
                "Install Git, ripgrep, Bubblewrap and desktop libraries from Debian in ${console.item.name}. Setup uses PRoot without Android root. Cutefish will then download the coding tool you selected into your Linux Home."
                else if(request.name=="hangover-wine")
                "Install Hangover and Wine Mono (335 MB from GitHub) plus Debian dependencies in ${console.item.name}. Keep 3 GiB free. Setup runs in PRoot without Android root while you work. Windows Apps updates daily by default. Change this in session settings. Only open trusted Windows programs. They can change your files."
                else "Luminux will install the ARM64 package and its dependencies in ${console.item.name}. Your ${console.mode.label} desktop will stay open. Package scripts run in PRoot without Android root."
            CutefishRequest.Maintenance.DARLING ->
                "Download 355 MB from Darling’s December 29 ARM64 nightly or reuse verified downloads. Keep 6 GiB free for setup and first launch. The runtime and Mac app data stay in this installation’s Home. No additional root access is requested. Only open apps you trust. They can access your Linux files."
            CutefishRequest.Maintenance.UPDATE ->
                "Luminux will refresh the package lists and upgrade installed Debian packages and managed Reef and Hangover components in ${console.item.name}. Your desktop will stay open. Reopen updated apps to use new versions."
            CutefishRequest.Maintenance.ENABLE ->
                "Luminux will update installed Debian packages in ${console.item.name} now and daily while Cutefish runs. This can use mobile data. Package scripts run in PRoot without Android root. Manage Reef and Windows Apps updates separately in session settings."
            CutefishRequest.Maintenance.DISABLE ->
                "Luminux will stop scheduling Debian updates for ${console.item.name}. Reef and Windows Apps keep their own schedules in session settings. You can still check for updates in the App Store."
            CutefishRequest.Maintenance.CHECK -> ""
        },Modifier.verticalScroll(rememberScrollState()))},
        confirmButton={Button({
            if(activity.resumed && Sessions.visible===console && inbox.pending===request &&
                !console.ending && console.exit==null && !console.confirmEnd) {
                when(request) {
                    is CutefishRequest.Panel -> {
                        dismiss()
                        request.open(activity)
                    }
                    is CutefishRequest.Browser -> {
                        dismiss()
                        request.open(activity)
                    }
                    is CutefishRequest.PackageAction -> {
                        console.performStoreAction(request)
                        dismiss()
                    }
                }
            }
        },enabled=canConfirm && !Sessions.opening) {
            Text(when(request) {
                is CutefishRequest.Panel -> "Open settings"
                is CutefishRequest.Browser -> "Open browser"
                is CutefishRequest.Install -> "Install"
                CutefishRequest.Maintenance.DARLING -> "Set up"
                CutefishRequest.Maintenance.UPDATE -> "Update all"
                CutefishRequest.Maintenance.ENABLE -> "Enable"
                CutefishRequest.Maintenance.DISABLE -> "Turn off"
                CutefishRequest.Maintenance.CHECK -> "Check"
            })
        }},
        dismissButton={TextButton(::dismiss) { Text("Cancel") }}
    )
}
