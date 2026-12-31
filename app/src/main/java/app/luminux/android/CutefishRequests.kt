package app.luminux.android

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.provider.Settings as AndroidSettings
import android.widget.Toast
import android.system.Os
import android.system.OsConstants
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
// variable inputs are a Debian package name, a private T3 capability or
// a separately validated, user-confirmed provider authorization request.
internal sealed interface CutefishRequest {
    // An empty marker can open the Android-owned picker, never supply
    // a device name, choose a battery or change an Android preference.
    data object Lapdock:CutefishRequest
    class Kvm(val system:Boolean=false,val render:Boolean=false):CutefishRequest
    data object ShowGuest:CutefishRequest
    sealed interface Confirmation:CutefishRequest

    enum class Panel(val token:String,val label:String,val settings:String):Confirmation {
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

    enum class Browser:Confirmation {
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

    // A desktop shortcut can request only one of these public landing pages.
    // Android supplies the full URL, including the path, after confirmation.
    enum class Chat(val token:String,val label:String,val url:String):CutefishRequest {
        CHATGPT("chatgpt","ChatGPT","https://chatgpt.com/"),
        CLAUDE("claude-desktop","Claude","https://claude.ai/"),
        ANTIGRAVITY("antigravity","Antigravity","https://antigravity.google.com/"),
        FREEBUFF("freebuff-desktop","Freebuff Desktop","https://freebuff.com/app"),
        DEEPSEEK("deepseek","DeepSeek","https://chat.deepseek.com/"),
        GEMINI("gemini","Gemini","https://gemini.google.com/app"),
        GROK("grok","Grok","https://grok.com/"),
        PERPLEXITY("perplexity","Perplexity","https://www.perplexity.ai/");

        fun intent()=Intent(Intent.ACTION_VIEW,Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)

    }

    // Deliberately no data-class toString, Parcelable, saved state or external intent.
    class T3 private constructor(val url:String, private val origin:String):Confirmation {
        fun allows(url:String)=url.startsWith("$origin/")
        companion object {
            private val pattern=Regex("""http://127[.]0[.]0[.]1:([1-9][0-9]{3,4})/pair#token=[A-Za-z0-9._~-]{8,1024}""")
            fun parse(url:String):T3? {
                val match=pattern.matchEntire(url) ?: return null
                val port=match.groupValues[1].toInt()
                return if(port in 1024..65535) T3(url,"http://127.0.0.1:$port") else null
            }
        }
    }

    sealed interface PackageAction:Confirmation { val operation:String }
    data class Install(val name:String):PackageAction { override val operation="install-$name" }
    enum class Maintenance(override val operation:String):PackageAction {
        DARLING("darling"), CHECK("check"), UPDATE("update"), ENABLE("auto-on"), DISABLE("auto-off")
    }

    companion object {
        private val binaryName=Regex("[a-z0-9][a-z0-9.+-]{0,78}[a-z0-9]")
        fun valid(name:String)=binaryName.matches(name)

        fun parse(filename:String,catalog:Boolean,kvm:Boolean=false):CutefishRequest? {
            if(filename.startsWith("luminux-control-"))
                return DeviceAction.entries.firstOrNull { filename=="luminux-control-${it.token}.request" }
            if(filename=="luminux-lapdock.request") return Lapdock
            if(filename=="luminux-browser.request") return Browser.DEFAULT
            if(filename=="luminux-brave.request") return Browser.BRAVE
            Chat.entries.firstOrNull { filename=="luminux-ai-${it.token}.request" }?.let { return it }
            Panel.entries.firstOrNull { filename=="luminux-${it.token}.request" }?.let { return it }
            if(!catalog) return null
            if(filename=="luminux-kvm.request") return if(kvm) Kvm() else null
            if(filename=="luminux-kvm-system.request") return if(kvm) Kvm(true) else null
            if(filename=="luminux-kvm-render.request") return if(kvm) Kvm(true,true) else null
            if(filename=="luminux-kvm-show.request") return if(kvm) ShowGuest else null
            if(filename=="luminux-install-luminux-kvm.request" && !kvm) return null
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
internal class CutefishInbox(private val directory:File,private val catalog:Boolean,private val kvm:Boolean=false) {
    private class Ticket(val authOnly:Boolean) { val claimed=AtomicBoolean(false) }
    @Volatile private var token:Ticket?=null
    var pending by mutableStateOf<CutefishRequest?>(null)
        private set

    fun arm(authOnly:Boolean=false) { if(pending==null) token=Ticket(authOnly) }
    fun clear() { token=null; pending=null }

    // The two nonempty markers are consumed once from this session's private /tmp.
    // Check the open descriptor, including owner, before reading even one byte.
    private fun privateRequest(file:File,auth:Boolean):CutefishRequest? = runCatching {
        // Android 8.0 uses the same ARM64 UAPI bit (02000000), but the
        // public OsConstants field first shipped on Android 8.1.
        val closeOnExec=if(Build.VERSION.SDK_INT>=27) OsConstants.O_CLOEXEC else 0x80000
        val fd=Os.open(file.path, OsConstants.O_RDONLY or OsConstants.O_NONBLOCK or
            OsConstants.O_NOFOLLOW or closeOnExec,0)
        try {
            val stat=Os.fstat(fd)
            if(!OsConstants.S_ISREG(stat.st_mode) || stat.st_uid!=android.os.Process.myUid() ||
                stat.st_nlink!=1L || (stat.st_mode and 0x1ff)!=(OsConstants.S_IRUSR or OsConstants.S_IWUSR) ||
                stat.st_size !in 1L..(if(auth) 8192L else 1100L))
                return@runCatching null
            val bytes=ByteArray(stat.st_size.toInt()+1)
            if(Os.read(fd,bytes,0,bytes.size)!=bytes.size-1) return@runCatching null
            val value=String(bytes,0,bytes.size-1,Charsets.US_ASCII)
            val parsed=if(auth) BrowserAuth.parse(value) ?: return@runCatching null else CutefishRequest.T3.parse(value)
            val current=Os.lstat(file.path)
            if(current.st_dev!=stat.st_dev || current.st_ino!=stat.st_ino) return@runCatching null
            Files.delete(file.toPath())
            parsed
        } finally {
            Os.close(fd)
        }
    }.getOrNull()

    internal fun readMarker(filename:String):CutefishRequest? {
        if(filename=="luminux-t3.request") return privateRequest(File(directory,filename),false)
        if(filename=="luminux-auth.request") return privateRequest(File(directory,filename),true)
        val request=CutefishRequest.parse(filename,catalog,kvm) ?: return null
        val attributes=runCatching {
            Files.readAttributes(File(directory,filename).toPath(),BasicFileAttributes::class.java,NOFOLLOW_LINKS)
        }.getOrNull() ?: return null
        return request.takeIf { attributes.isRegularFile && attributes.size()==0L }
    }

    // FileObserver thread. No symlinks are followed.
    fun offer(filename:String,main:Handler) {
        val current=token ?: return
        if(current.claimed.get()) return
        if(filename=="luminux-kvm-show.request") {
            if(!current.authOnly) return
        } else if(current.authOnly && filename!="luminux-auth.request" && filename!="luminux-kvm.request") return
        val request=readMarker(filename) ?: return
        if(current.claimed.compareAndSet(false,true)) main.post {
            if(token===current) {
                token=null
                pending=request
            }
        }
    }

    fun fromWorkspace(request:BrowserAuth):Boolean {
        val current=token ?: return false
        if(!current.authOnly || !current.claimed.compareAndSet(false,true)) return false
        token=null
        pending=request
        return true
    }
}

@Composable
internal fun CutefishDeviceControls(batteries:DesktopBattery?=null) {
    val activity=LocalActivity.current as? MainActivity ?: return
    Text("Android settings",style=MaterialTheme.typography.titleMedium)
    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
        for(panel in listOf(CutefishRequest.Panel.WIFI,CutefishRequest.Panel.BLUETOOTH))
            OutlinedButton({panel.open(activity)},Modifier.weight(1f).heightIn(min=48.dp),
                contentPadding=PaddingValues(horizontal=6.dp)) { Text(panel.label) }
    }
    if(batteries!=null) {
        var showing by remember(batteries) { mutableStateOf(false) }
        OutlinedButton({ showing=true },Modifier.fillMaxWidth().heightIn(min=48.dp)) { Text("Lapdock battery") }
        if(showing) LapdockDialog(batteries) { showing=false }
    }
    HorizontalDivider()
}

@Composable
internal fun CutefishPrompt(console:Console) {
    val inbox=console.cutefishInbox ?: return
    val activity=LocalActivity.current as? MainActivity ?: return
    if(Sessions.visible!==console || console.desktop?.ready!=true ||
        console.exit!=null || console.ending || console.confirmEnd) return
    var active by remember(inbox) { mutableStateOf<CutefishRequest.T3?>(null) }
    var chooser by remember(inbox) { mutableStateOf<DeviceAction?>(null) }
    chooser?.let {
        ConnectionDialog(activity,it,console) {
            console.deviceAccess.report("Device controls closed")
            chooser=null
        }
        return
    }
    val inWorkspace=active!=null
    active?.let { workspace ->
        T3Window(workspace,{ activity.resumed && inbox.fromWorkspace(it) }) {
            inbox.clear()
            active=null
        }
    }
    if(!activity.resumed) return
    // A quick trip through a Settings panel may pause and resume between
    // Compose frames. Re-arm even if no frame observed resumed=false.
    DisposableEffect(inbox,activity.resumeEpoch,inWorkspace) {
        inbox.arm(inWorkspace)
        onDispose { inbox.clear() }
    }
    fun dismiss() { inbox.clear(); inbox.arm(inWorkspace) }
    val link=inbox.pending
    if(link is BrowserAuth || link is CutefishRequest.Chat) {
        BrowserPrompt(activity,console,link,::dismiss)
        return
    }
    if(link is CutefishRequest.Kvm) {
        KvmPrompt(activity,console,link,inWorkspace) { started ->
            if(started) active=null
            dismiss()
        }
        return
    }
    if(link==CutefishRequest.ShowGuest) {
        // No new worker or authorization. A session-local click only uncovers
        // the existing desktop, where the provider still needs approval.
        AlertDialog(onDismissRequest=::dismiss,
            title={ Text("Return to Cutefish?") },
            text={ Text("The KVM browser is in Cutefish. Your T3 server will keep running.") },
            confirmButton={ Button({
                if(activity.resumed && inbox.pending===link) {
                    active=null
                    dismiss()
                }
            }) { Text("Show Cutefish") } },
            dismissButton={ TextButton(::dismiss) { Text("Stay in T3") } })
        return
    }
    if(inWorkspace) return
    val action=inbox.pending as? DeviceAction
    if(action!=null) {
        if(action.kind==DeviceKind.CHOOSER) {
            LaunchedEffect(action) {
                if(canChangeDevice(console,activity,action)) {
                    inbox.clear()
                    chooser=action
                } else dismiss()
            }
        } else DeviceApproval(console,activity,action,::dismiss)
        return
    }
    if(inbox.pending==CutefishRequest.Lapdock) {
        val battery=console.batteries
        if(battery==null) LaunchedEffect(inbox) { dismiss() }
        else LapdockDialog(battery,::dismiss)
        return
    }
    val request=inbox.pending as? CutefishRequest.Confirmation ?: return
    val store=console.store
    val offerNative=request is CutefishRequest.PackageAction && store?.supportsNative(request.operation)==true
    var useNative by remember(request) { mutableStateOf(offerNative) }
    if(request is CutefishRequest.PackageAction) {
        if(store==null || store.busy || (request==CutefishRequest.Maintenance.CHECK && !offerNative)) {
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
            is CutefishRequest.T3 -> "Open T3 Code in Luminux?"
            is CutefishRequest.Panel -> "Open Android ${request.label}?"
            is CutefishRequest.Browser -> if(request==CutefishRequest.Browser.BRAVE) "Open Brave on Android?" else "Open Android browser?"
            is CutefishRequest.Install -> when(request.name) {
                "brave-browser" -> "Install Brave?"
                "cutefish-reef" -> "Install Reef?"
                "hangover-wine" -> "Install Windows Apps?"
                "luminux-coding-deps" -> "Install libraries and tools for AI apps?"
                "luminux-kvm" -> "Install the KVM browser?"
                else -> "Install ${request.name}?"
            }
            CutefishRequest.Maintenance.DARLING -> "Set up experimental Darling?"
            CutefishRequest.Maintenance.UPDATE -> "Update packages?"
            CutefishRequest.Maintenance.ENABLE -> "Enable automatic updates?"
            CutefishRequest.Maintenance.DISABLE -> "Turn off automatic updates?"
            CutefishRequest.Maintenance.CHECK -> "Check for updates"
        })},
        text={Column(Modifier.verticalScroll(rememberScrollState())) {
            Text(when(request) {
            is CutefishRequest.T3 ->
                "Connect to the local server requested by ${console.item.name}. Only open it if you just started T3 Code. Keep the Linux server running and choose Supervised permissions before working on a project."
            is CutefishRequest.Panel ->
                "Cutefish asked to open ${request.label} on this device. Your desktop will keep running."
            is CutefishRequest.Browser ->
                (if(request==CutefishRequest.Browser.BRAVE) "If Brave is unavailable, Android will open your default browser instead. "
                else "You can use your phone’s browser separately. ")+
                "Your desktop will keep running. Luminux won’t send a web address."
            is CutefishRequest.Install -> if(request.name=="cutefish-reef")
                "Download the closed-source ARM64 Reef runtime, WebKit and Toolkit from Cutefish and dependencies from Debian in ${console.item.name}. Your desktop stays open. Scripts run in PRoot without Android root. Reef updates daily by default while Cutefish runs. Change this in session settings. Only open trusted Mac apps."
                else if(request.name=="brave-browser")
                "Install Brave Stable from Brave’s signed ARM64 repository and dependencies from Debian in ${console.item.name}. Keep 2 GiB free. Setup uses PRoot without Android root. Brave follows Debian’s update schedule. Your kernel must support the browser sandbox for sign-in."
                else if(request.name=="luminux-coding-deps")
                "Install Git, ripgrep, Bubblewrap and desktop libraries from Debian in ${console.item.name}. Setup uses PRoot without Android root. Cutefish will then download the AI app you selected into your Linux Home."
                else if(request.name=="luminux-kvm")
                "Install QEMU and build a separate ARM64 Debian image with Chromium in ${console.item.name}. Keep 5 GiB free for setup. Installation uses PRoot without Android root. Starting the virtual machine is a separate step and requires root approval and KVM support."
                else if(request.name=="hangover-wine")
                "Install Hangover and Wine Mono (335 MB from GitHub) plus Debian dependencies in ${console.item.name}. Keep 3 GiB free. Setup runs in PRoot without Android root while you work. Windows Apps updates daily by default. Change this in session settings. Only open trusted Windows programs. They can change your files."
                else "Luminux will install the ARM64 package and its dependencies in ${console.item.name}. Your ${console.mode.label} desktop will stay open. Package scripts run in PRoot without Android root."
            CutefishRequest.Maintenance.DARLING ->
                "Download 355 MB from Darling’s December 29 ARM64 nightly or reuse verified downloads. Keep 6 GiB free for setup and first launch. The runtime and Mac app data stay in this installation’s Home. No additional root access is requested. Only open apps you trust. They can access your Linux files."
            CutefishRequest.Maintenance.UPDATE ->
                "Luminux will refresh the package lists and upgrade installed Debian packages and managed Brave, Reef and Hangover components in ${console.item.name}. Your desktop will stay open. Reopen updated apps to use new versions."
            CutefishRequest.Maintenance.ENABLE ->
                "Luminux will update installed Debian packages and managed Brave in ${console.item.name} now and daily while Cutefish runs. This can use mobile data. Package scripts run in PRoot without Android root. Manage Reef and Windows Apps updates separately in session settings."
            CutefishRequest.Maintenance.DISABLE ->
                "Luminux will stop scheduling Debian and managed Brave updates for ${console.item.name}. Reef and Windows Apps keep their own schedules in session settings. You can still check for updates in the App Store."
            CutefishRequest.Maintenance.CHECK -> "Refresh the signed package lists and check for updates. No packages will be installed."
            })
            if(offerNative) {
                SettingSwitch("Use native chroot for downloads",useNative) { useNative=it }
                Text(if(useNative) "Luminux requests root for private mounts. APT runs as the app user. Turn this off to use PRoot if a download fails."
                    else "Use PRoot for this operation without requesting Android root.",style=MaterialTheme.typography.bodySmall)
            }
        }},
        confirmButton={Button({
            if(activity.resumed && Sessions.visible===console && inbox.pending===request &&
                !console.ending && console.exit==null && !console.confirmEnd) {
                when(request) {
                    is CutefishRequest.T3 -> {
                        inbox.clear()
                        active=request
                    }
                    is CutefishRequest.Panel -> {
                        dismiss()
                        request.open(activity)
                    }
                    is CutefishRequest.Browser -> {
                        dismiss()
                        request.open(activity)
                    }
                    is CutefishRequest.PackageAction -> {
                        console.performStoreAction(request,useNative && offerNative)
                        dismiss()
                    }
                }
            }
        },enabled=canConfirm && !Sessions.opening) {
            Text(when(request) {
                is CutefishRequest.T3 -> "Open T3 Code"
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
