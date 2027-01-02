package app.luminux.android

import android.content.Context
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.ui.*
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
private fun RuntimeUpdates(item:Installed,runtime:ManagedRuntime) {
    val prefs=LocalContext.current.getSharedPreferences("cutefish-updates",Context.MODE_PRIVATE)
    val key=runtime.enabledKey(item.folder.name)
    var enabled by remember(key) { mutableStateOf(prefs.getBoolean(key,true)) }
    SettingSwitch("Update ${runtime.label} automatically",enabled) {
        prefs.edit().putBoolean(key,it).apply()
        enabled=it
    }
    Text("Checks installed ${runtime.label} components daily while Cutefish is running. May use mobile data.",
        style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
}

@Composable
internal fun SettingSwitch(title:String,checked:Boolean,enabled:Boolean=true,onChange:(Boolean)->Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min=48.dp)
        .toggleable(checked,enabled=enabled,role=Role.Switch,onValueChange=onChange),
        verticalAlignment=Alignment.CenterVertically) {
        Text(title,Modifier.weight(1f),fontWeight=FontWeight.Medium,
            color=if(enabled) LocalContentColor.current else colors.onSurfaceVariant)
        Switch(checked,null,enabled=enabled)
    }
}

@Composable
private fun X11Presentation(driver:String,checked:Boolean,launch:Boolean,onChange:(Boolean)->Unit) {
    val api=android.os.Build.VERSION.SDK_INT
    val available=useHardwareFrames(api,false,driver,true)
    SettingSwitch(if(launch) "Direct presentation" else "X11 direct presentation",
        available && checked,enabled=available,onChange=onChange)
    Text(when {
        api<33 -> "X11 direct presentation requires Android 13 or later."
        !available -> "Choose System Vulkan or an imported Vulkan driver under Graphics driver."
        launch -> "Send changed regions to the Vulkan viewer using hardware buffers. Turn this off if you see missing or frozen areas."
        else -> "Use hardware buffers for the next X11 session. Wayland has its own setting."
    },style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SystemSheet(item:Installed, dismiss:()->Unit, check:()->Unit) {
    Homes.working[item.folder]?.let {
        HomeMoveDialog(item,it,dismiss)
        return
    }
    val context=LocalContext.current
    val launchView=LocalView.current
    val session=Sessions.live[item.folder]
    if(session!=null) EndSessionDialog(session)
    val known=item.catalogProfile!=null
    val prefs=remember(context){context.getSharedPreferences("desktops",Context.MODE_PRIVATE)}
    val keyName="resolution-"+item.folder.name
    val id=item.folder.name
    var importProfile by rememberSaveable(keyName) {
        mutableStateOf(DesktopProfile.entries.firstOrNull { it.name==prefs.getString("profile-$id",null) })
    }
    val profile=item.desktopProfile(importProfile)
    val alpine=profile==DesktopProfile.ALPINE
    var environment by rememberSaveable(keyName) {
        mutableStateOf(profile?.environments?.firstOrNull { it.name==prefs.getString("environment-$id",null) }
            ?: item.initialEnvironment.takeIf { profile!=null && it in profile.environments } ?: DesktopEnvironment.LXQT)
    }
    val supportsWayland=profile?.waylandAvailable(environment)==true
    var driver by remember(prefs,id,item.driver){ mutableStateOf(savedDriver(context,item)) }
    var resolution by rememberSaveable(keyName) {
        mutableStateOf(Resolution.entries.find {it.name==prefs.getString(keyName,null)} ?: Resolution.HD)
    }
    val size=resolution.standard
    var audio by rememberSaveable(keyName){ mutableStateOf(prefs.getBoolean("audio-"+item.folder.name,true)) }
    var preferWayland by rememberSaveable(keyName){
        mutableStateOf(android.os.Build.VERSION.SDK_INT>=30 && prefs.getBoolean("wayland-"+item.folder.name,false))
    }
    val cutefish=environment==DesktopEnvironment.CUTEFISH
    val wayland=supportsWayland && (cutefish || preferWayland)
    var waylandDirect by rememberSaveable(keyName) {
        mutableStateOf(prefs.getBoolean("hardwareFrames-$id",true))
    }
    // The idle switch saves immediately. Launch edits are scoped to the dialog.
    // Switching to Canvas suspends it without overwriting the Vulkan choice.
    val x11Key="x11HardwareFrames-$id"
    var x11Direct by remember(prefs,x11Key) { mutableStateOf(prefs.getBoolean(x11Key,false)) }
    fun setX11Direct(value:Boolean) {
        prefs.edit().putBoolean(x11Key,value).apply()
        x11Direct=value
    }
    var compositor by rememberSaveable(keyName) {
        mutableStateOf(prefs.getBoolean("vkCompositor-"+item.folder.name,false))
    }
    var gpu by rememberSaveable(keyName,cutefish){ mutableStateOf(prefs.getBoolean("gpu-"+item.folder.name,cutefish)) }
    var includeReef by rememberSaveable(id){ mutableStateOf(prefs.getBoolean("include-reef-$id",true)) }
    var includeWindows by rememberSaveable(id){ mutableStateOf(prefs.getBoolean("include-windows-$id",true)) }
    var zink by rememberSaveable(keyName){ mutableStateOf(prefs.getBoolean("zink-"+item.folder.name,true)) }
    var mode by rememberSaveable(keyName){ mutableStateOf(item.mode) }
    var dock by rememberSaveable(keyName) { mutableStateOf(prefs.getString(DOCK_SYSTEM,null)==item.folder.name) }
    var names by remember { mutableStateOf("") }
    var action by rememberSaveable(keyName) { mutableStateOf<Task?>(null) }
    val canRefreshNatively=action==Task.REFRESH && item.canUseNativeApt(Task.REFRESH)
    var nativeRefresh by rememberSaveable(keyName,action) { mutableStateOf(true) }
    var launchX11Direct by rememberSaveable(x11Key,action,x11Direct) { mutableStateOf(x11Direct) }
    val nativeKey=nativeCutefishKey(id)
    var nativeShell by rememberSaveable(nativeKey,action) {
        mutableStateOf(cutefish && prefs.getBoolean(nativeKey,false))
    }
    val nativeCutefish=action==Task.DESKTOP && cutefish && nativeShell
    val cutefishFramesKey=cutefishDirectKey(id)
    var cutefishDirect by rememberSaveable(cutefishFramesKey,action) {
        mutableStateOf(prefs.getBoolean(cutefishFramesKey,true))
    }
    val storeReady=if(action==Task.DESKTOP && cutefish) produceState<Boolean?>(null,item.folder) {
        value=withContext(Dispatchers.IO) { item.hasCutefishStore() }
    }.value else null
    val serviceKey=cutefishServicesKey(id,mode)
    var desktopServices by rememberSaveable(serviceKey,action) {
        mutableStateOf(prefs.getBoolean(serviceKey,true))
    }
    val allowDesktopServices=cutefish && known && storeReady==true && desktopServices
    val darlingKey=darlingProotKey(id)
    val showDarlingProot=storeReady==true && item.canSelectDarlingProot(mode,environment)
    var darlingProot by rememberSaveable(darlingKey,action) {
        mutableStateOf(prefs.getBoolean(darlingKey,false))
    }
    fun open(task:Task) {
        dismiss()
        if(task==Task.SETUP || task==Task.DESKTOP) {
            if(task==Task.SETUP && cutefish) prefs.edit().putBoolean("include-reef-$id",includeReef)
                .putBoolean("include-windows-$id",includeWindows).apply()
            prefs.edit().putString("environment-$id",environment.name)
                .putString("profile-$id",if(known) null else profile?.name).apply()
        }
        if(task==Task.DESKTOP) prefs.edit().putString(keyName,resolution.name)
            .putBoolean("audio-"+item.folder.name,audio)
            .putBoolean("wayland-"+item.folder.name,preferWayland)
            .putBoolean("hardwareFrames-$id",waylandDirect)
            .putBoolean("vkCompositor-"+item.folder.name,compositor)
            .putBoolean("gpu-"+item.folder.name,gpu)
            .putBoolean("zink-"+item.folder.name,zink).apply {
                if(!wayland && launchX11Direct!=x11Direct) putBoolean(x11Key,launchX11Direct)
                if(cutefish) putBoolean(nativeKey,nativeCutefish)
                if(cutefish && known && storeReady==true) putBoolean(serviceKey,desktopServices)
                if(nativeCutefish) putBoolean(cutefishFramesKey,cutefishDirect)
                if(showDarlingProot) putBoolean(darlingKey,darlingProot)
                if(dock) {
                    putString(DOCK_SYSTEM,item.folder.name)
                    putString(DOCK_MODE,mode.name)
                    putString("dock-environment-$id",environment.name)
                    putString("dock-profile-$id",profile?.name)
                } else if(prefs.getString(DOCK_SYSTEM,null)==item.folder.name) {
                    remove(DOCK_SYSTEM)
                    remove(DOCK_MODE)
                }
            }.apply()
        val hz=if(task==Task.DESKTOP) streamTarget(launchView.display?.rates(),null,0) else 60
        val direct=if(wayland) waylandDirect else useHardwareFrames(android.os.Build.VERSION.SDK_INT,false,driver,launchX11Direct)
        val nativeApt=task==Task.REFRESH && canRefreshNatively && nativeRefresh
        Sessions.open(context,item,task,names,LaunchOptions(if(nativeApt) Mode.CHROOT else mode,size,audio,gpu,zink,hz,wayland,direct,compositor,
            environment,importProfile,nativeCutefish=nativeCutefish,cutefishDirect=cutefishDirect,includeReef=includeReef,
            includeWindows=includeWindows,darlingProot=showDarlingProot && darlingProot,nativeApt=nativeApt,
            cutefishServices=allowDesktopServices))
    }
    val selected=action
    val valid=when(selected) {
        Task.INSTALL -> runCatching { packages(alpine,names) }.isSuccess
        Task.DESKTOP -> !cutefish || !known || storeReady!=null
        else -> true
    }
    fun back() { if(selected==null) dismiss() else action=null }
    BackHandler { back() }
    Box(Modifier.fillMaxSize().imePadding().padding(horizontal=18.dp,vertical=8.dp),
        contentAlignment=Alignment.TopCenter) {
      Surface(Modifier.widthIn(max=520.dp).fillMaxWidth(),shape=RoundedCornerShape(28.dp),
          color=colors.surfaceContainer) {
        Column(Modifier.padding(20.dp), verticalArrangement=Arrangement.spacedBy(14.dp)) {
          Row(verticalAlignment=Alignment.CenterVertically) {
              IconButton({back()}) { Icon(Icons.Rounded.ArrowBack,"Back") }
              Text(selected?.label(environment) ?: item.name,style=MaterialTheme.typography.titleLarge)
          }
          key(selected) {
          Column(Modifier.weight(1f,fill=false).fillMaxWidth().verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(12.dp)){
            if(selected!=null) {
                if(selected==Task.DESKTOP) {
                    if(item.mode==Mode.CHROOT) {
                        Text("Desktop runtime",style=MaterialTheme.typography.titleMedium)
                        Column(Modifier.selectableGroup()) {
                            listOf(Mode.CHROOT, Mode.PROOT).forEach { value ->
                                Row(Modifier.fillMaxWidth().heightIn(min=48.dp)
                                    .selectable(value==mode, role=Role.RadioButton, onClick={mode=value}),
                                    verticalAlignment=Alignment.CenterVertically) {
                                    RadioButton(value==mode,null)
                                    Spacer(Modifier.width(12.dp))
                                    Text(if(value==Mode.CHROOT) "Native chroot" else "PRoot compatibility mode")
                                }
                            }
                        }
                        Text(if(mode==Mode.CHROOT) "Root sets up private mounts. ${environment.label} runs as the app user. If the kernel lacks private process IDs, Linux shares Android’s process IDs."
                            else "PRoot will use this chroot installation’s files without Android root. Your terminal stays in chroot.")
                    } else Text("${environment.label} runs in PRoot without Android root.")
                    if(cutefish && known && storeReady==true) {
                        SettingSwitch("Trust this Cutefish desktop",desktopServices) { desktopServices=it }
                        Text("While visible, any desktop app can adjust media volume, brightness and sleep, and install Linux packages, including local .deb files, through PRoot. Package scripts can change Linux files and repositories."+
                            if(mode==Mode.CHROOT) " Apps can also start KVM using existing root access. They can read and change all of Home, including credentials." else "",
                            style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
                        if(desktopServices && storagePreferences(context,item).getBoolean(ANDROID_FILES,false))
                            Text("Android files sharing is selected. With All files access, desktop apps can read, edit and delete files in Internal storage.",
                                style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
                    }
                    Text("Display server",style=MaterialTheme.typography.titleMedium)
                    FlowRow(horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                        if(!cutefish) FilterChip(!wayland,{preferWayland=false},label={Text("X11")})
                        if(supportsWayland) FilterChip(wayland,{preferWayland=true},enabled=android.os.Build.VERSION.SDK_INT>=30,
                            label={Text("Wayland")})
                    }
                    if(cutefish) {
                        if(storeReady==false) {
                            Text("Run Install Cutefish preview again to update the ARM64 catalog and browser launcher for Chromium, Brave and Vivaldi. Your files and desktop settings are kept.",
                                style=MaterialTheme.typography.bodyMedium)
                        }
                        Row(Modifier.fillMaxWidth().heightIn(min=48.dp)
                            .toggleable(nativeShell,role=Role.Checkbox,onValueChange={ nativeShell=it }),
                            verticalAlignment=Alignment.CenterVertically) {
                            Checkbox(nativeShell,onCheckedChange=null)
                            Spacer(Modifier.width(12.dp))
                            Text("Native Cutefish shell and dock",fontWeight=FontWeight.Medium)
                        }
                        Text("Experimental · The nested Wayland shell follows the desktop FPS limit. Turn this off to use the LXQt panel.",
                            style=MaterialTheme.typography.bodyMedium)
                        if(nativeCutefish) {
                            SettingSwitch("Direct Cutefish frames",cutefishDirect) { cutefishDirect=it }
                            Text("Send frames from Cutefish to Android without labwc capture. Changing resolution or scale during a session switches to labwc capture until restart.",
                                style=MaterialTheme.typography.bodySmall)
                        }
                        if(showDarlingProot) {
                            SettingSwitch("Experimental PRoot for Darling",darlingProot) { darlingProot=it }
                            Text("Use this to test Mac apps. Linux browsers may fail to start. Turn this off before your next launch to restore ordinary PRoot.",
                                style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
                        }
                        Text("Tap Quick settings on the phone, press Back or use Ctrl+M for session controls. Apps, sign-ins and settings stay in Cutefish.",
                            style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
                    }
                    else if(wayland) Text("Experimental · labwc runs native Wayland apps and supports X11 through Xwayland. Run Install LXQt once to add Wayland. Use the toolbar for touch typing.",style=MaterialTheme.typography.bodyMedium)
                    else if(supportsWayland && android.os.Build.VERSION.SDK_INT<30) Text("Wayland requires Android 11 or later.")
                    if(!wayland) X11Presentation(driver,launchX11Direct,launch=true) { launchX11Direct=it }
                    else if(useHardwareFrames(android.os.Build.VERSION.SDK_INT,wayland,driver,true)) {
                        SettingSwitch("Direct presentation",waylandDirect) { waylandDirect=it }
                        Text(if(driver==CANVAS) "Send hardware buffers to SurfaceControl. Turn this off to use the bitmap viewer."
                            else "Share hardware buffers with the Vulkan display driver. Turn off to use the bitmap viewer.",
                            style=MaterialTheme.typography.bodySmall)
                    }
                    Text("Resolution",style=MaterialTheme.typography.titleMedium)
                    Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                        Resolution.entries.forEach { size ->
                            FilterChip(resolution==size,{resolution=size},label={Text("${size.height}p")})
                        }
                    }
                    Text("${size.width} × ${size.height}  ·  "+if(gpu) "GPU requested" else "Software rendering")
                    Text("Refresh rate · Auto (highest available)",style=MaterialTheme.typography.bodyMedium)
                    Text("The phone keeps a 16∶9 view. The desktop fills external screens by default. In DeX, press Ctrl+M for the toolbar.",style=MaterialTheme.typography.bodyMedium)
                    HorizontalDivider()
                    SettingSwitch("Desktop audio",audio){audio=it}
                    SettingSwitch("Try GPU acceleration",gpu){gpu=it}
                    if(nativeCutefish) Text(if(gpu && zink)
                        "Cutefish checks Vulkan and Zink on a compatible GPU. If the app frame test fails, the GPU desktop stays open. See Session details for the result."
                        else "Cutefish uses software EGL. Enable GPU acceleration and Zink to try the GPU for the shell.",
                        style=MaterialTheme.typography.bodyMedium)
                    else if(!alpine) Text(if(wayland) "Pixman composes the desktop on the CPU. Linux apps can use the GPU."
                        else "Experimental on X11. Linux tests its own driver and uses software rendering if the test fails.",style=MaterialTheme.typography.bodyMedium)
                    if(gpu) {
                        Text("Shares one accessible GPU device with Linux. This choice is saved for this installation.",style=MaterialTheme.typography.bodyMedium)
                        if(wayland && alpine) {
                            SettingSwitch("Try Vulkan compositor",compositor) { compositor=it }
                            Text("Experimental on Xclipse. Uses Pixman if the DRM device, DMA-BUF or frame capture check fails. Adreno KGSL uses Pixman.",style=MaterialTheme.typography.bodySmall)
                        }
                        SettingSwitch(if(nativeCutefish) "Use Zink for Cutefish and OpenGL" else "Use Zink for OpenGL",zink){zink=it}
                        if(!nativeCutefish) Text("If direct OpenGL fails, try OpenGL over hardware Vulkan. Software rendering stays available.",style=MaterialTheme.typography.bodyMedium)
                    }
                    HorizontalDivider()
                    SettingSwitch("Start on monitor connection",dock) { dock=it }
                    Text("Use this system on both screens when Luminux is open. Saves these launch settings and replaces any previous monitor default."+
                        if(mode==Mode.CHROOT) " Confirm before requesting root." else "",
                        style=MaterialTheme.typography.bodySmall)
                    if(!cutefish) Text("Upgrading an existing desktop? Run ${Task.SETUP.label(environment)} once to add the desktop tools.",style=MaterialTheme.typography.bodyMedium)
                } else {
                    if(canRefreshNatively) SettingSwitch("Refresh in native chroot",nativeRefresh) { nativeRefresh=it }
                    if(canRefreshNatively && nativeRefresh)
                        Text("Luminux requests root to set up private mounts, then refreshes the signed package lists as the app user. If that fails, turn this off to try PRoot.")
                    else Text("Luminux uses PRoot for maintenance on this installation. Package scripts can change Linux files without Android root. Keep Luminux open until it finishes.")
                    if(selected==Task.REFRESH && cutefish) Text("Also updates the Debian catalog in the Cutefish App Store when available.")
                    if(item.mode==Mode.CHROOT) Text("Your terminal stays in chroot. Apps use the same files in whichever runtime you select at desktop launch.",fontWeight=FontWeight.Medium)
                }
                if(selected==Task.INSTALL) {
                    Text("Package names",style=MaterialTheme.typography.labelLarge)
                    androidx.compose.foundation.text.BasicTextField(
                        value=names,onValueChange={names=it},singleLine=true,
                        modifier=Modifier.fillMaxWidth()
                            .border(1.dp,if(names.isNotEmpty()&&!valid) colors.error else colors.outline,RoundedCornerShape(14.dp))
                            .padding(14.dp),
                        textStyle=MaterialTheme.typography.bodyLarge.copy(color=colors.onSurface),
                        cursorBrush=androidx.compose.ui.graphics.SolidColor(colors.primary),
                        decorationBox={ field ->
                            Box {
                                if(names.isEmpty()) Text("e.g. nano git", color=colors.onSurfaceVariant)
                                field()
                            }
                        })
                    if(names.isNotEmpty()&&!valid) Text("Enter up to 20 package names separated by spaces.",color=colors.error)
                }
                if(selected==Task.SETUP && profile!=null) {
                    Text("Installs or updates ${environment.label}, TigerVNC, PulseAudio and Mesa. Allow at least ${profile.freeGiB(environment,includeWindows)} GiB free.")
                    if(cutefish) {
                        Text("Luminux verifies the signing key and nightly packages from download.cutefish.org. Choose the native shell at launch or keep the default LXQt panel.")
                        SettingSwitch("Include Reef for Mac apps",includeReef) { includeReef=it }
                        if(includeReef) {
                            Text("Downloads the closed-source Reef runtime, WebKit and Toolkit directly from Cutefish. Supports some Apple silicon apps. Only open apps you trust.")
                            if(known) RuntimeUpdates(item,ManagedRuntime.REEF)
                        }
                        HorizontalDivider()
                        SettingSwitch("Include Windows Apps",includeWindows) { includeWindows=it }
                        if(includeWindows) {
                            Text("Hangover and Wine Mono download from GitHub (335 MB) plus Debian dependencies. Open compatible .exe programs and .msi installers for ARM64, x86 and x64. Only open trusted files.")
                            if(known) RuntimeUpdates(item,ManagedRuntime.WINDOWS)
                        } else if(known) {
                            Text("You can install Windows Apps later from the Cutefish App Store. Existing Windows apps stay installed.")
                        }
                        Text(if(known) "The App Store includes offline apps and a searchable catalog of ARM64 Debian packages. Online installs keep the desktop open."
                            else "The App Store includes offline apps. Use the terminal for repository packages on a custom image.")
                        Text("Wi-Fi and Bluetooth status appear in Cutefish Settings. Device pairing stays in Session details.",
                            style=MaterialTheme.typography.bodySmall,color=colors.onSurfaceVariant)
                    }
                    else if(!alpine) Text("Packages come from ${profile.label} through APT. "+if(supportsWayland) "Choose X11 or Wayland at launch." else "GPU acceleration on X11 is optional.")
                    if(environment==DesktopEnvironment.PLASMA) Text("Starts the Plasma shell with Openbox, Dolphin and Konsole. System services and host power actions are unavailable.")
                    if(!known) Text("Only continue if this imported image matches the selected release. Setup checks its release before installing packages.")
                }
            } else {
                Text(item.mode.label+"  ·  Internal Linux system  ·  "+item.folder.name.takeLast(6))
                InstanceStorage(item)
                if(cutefish && known) ManagedRuntime.entries.forEach { RuntimeUpdates(item,it) }
                DriverPicker(driver,profile!=null){
                    prefs.edit().putString(driverKey(item),it).apply()
                    driver=it
                }
                if(session==null && profile!=null && !cutefish)
                    X11Presentation(driver,x11Direct,launch=false,onChange=::setX11Direct)
                if(session!=null) {
                    Text(when {
                        session.ending -> "Ending session…"
                        session.exit==null -> "Active · "+session.title
                        else -> "Finished · Exit ${session.exit}"
                    })
                    Button({dismiss();Sessions.visible=session},Modifier.fillMaxWidth(),enabled=!session.ending){
                        Text(if(session.exit==null) "Resume session" else "View result")
                    }
                    if(session.exit==null && !session.ending) {
                        OutlinedButton({session.confirmEnd=true},Modifier.fillMaxWidth()) {
                            Icon(Icons.Rounded.PowerSettingsNew,null)
                            Spacer(Modifier.width(8.dp))
                            Text("End session")
                        }
                    }
                } else {
                    if(item.mode==Mode.CHROOT) Text("Opening the shell requests root to enter the filesystem, then runs as the app user.")
                    Button({open(Task.SHELL)},Modifier.fillMaxWidth()){Text("Open terminal")}
                    if(known){
                        OutlinedButton({action=Task.REFRESH},Modifier.fillMaxWidth()){Text("Refresh packages")}
                        OutlinedButton({action=Task.INSTALL},Modifier.fillMaxWidth()){Text("Install packages")}
                    }
                    HorizontalDivider()
                    if(!known) {
                        Text("Desktop profile",style=MaterialTheme.typography.titleMedium)
                        Text("For compatible ARM64 imports only. Choose the release that matches this image.",style=MaterialTheme.typography.bodyMedium)
                        FlowRow(horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                            for(option in DesktopProfile.entries.filterNot { it.musl }) {
                                FilterChip(profile==option,{
                                    importProfile=if(profile==option) null else option
                                    if(environment !in importProfile?.environments.orEmpty()) environment=DesktopEnvironment.LXQT
                                    if(importProfile==null) prefs.edit().remove("profile-$id").apply()
                                },label={Text(option.label)})
                            }
                        }
                    }
                    if(profile!=null) {
                        Text("Desktop environment",style=MaterialTheme.typography.titleMedium)
                        FlowRow(horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                            for(option in profile.environments) {
                                if(option==DesktopEnvironment.CUTEFISH && android.os.Build.VERSION.SDK_INT<30) continue
                                FilterChip(environment==option,{environment=option},label={Text(option.label)})
                            }
                        }
                        Text(when {
                            cutefish -> "Wayland · Cutefish nightly apps on labwc"
                            supportsWayland -> "X11 or Wayland · Experimental"
                            else -> "X11 · Experimental"
                        },style=MaterialTheme.typography.bodyMedium)
                        OutlinedButton({action=Task.SETUP},Modifier.fillMaxWidth()){Text(Task.SETUP.label(environment))}
                        Button({action=Task.DESKTOP},Modifier.fillMaxWidth()){Text(Task.DESKTOP.label(environment))}
                    }
                }
            }
          }
          }
          Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.End) {
              if(selected==null) {
                  if(session==null) TextButton(check) { Text("Run check") }
                  TextButton(dismiss) { Text("Close") }
              } else {
                  TextButton({back()}) { Text("Cancel") }
                  Button({open(selected)},enabled=valid){Text(if(allowDesktopServices) "Trust and start" else "Continue")}
              }
          }
        }
      }
    }
}

@Composable
private fun GraphicsStatus(report:GraphicsReport) {
    Text(report.verdict,style=MaterialTheme.typography.titleSmall,
        color=if(report.hardware) colors.primary else colors.onSurfaceVariant)
    Text(report.renderer)
    Text(report.detail,style=MaterialTheme.typography.bodyMedium)
}

@Composable
private fun GraphicsButton(nativeCutefish:Boolean,open:()->Unit) {
    FilledTonalIconButton(open,Modifier.size(48.dp).semantics {
        contentDescription=if(nativeCutefish) "Session details" else "Session details and graphics test"
    }) {
        Text("GPU",style=MaterialTheme.typography.labelMedium,fontWeight=FontWeight.Bold,maxLines=1)
    }
}

@Composable
private fun BoxScope.CutefishQuickSettings(size:DesktopSize,open:()->Unit) {
    // Match the actual phone viewport, including when the keyboard is open.
    // Prefer a free side, then the space below a letterboxed desktop. If
    // neither fits, keep the single button clear of the menu bar and dock.
    BoxWithConstraints(Modifier.matchParentSize()) {
        val viewport=desktopViewport(constraints.maxWidth,constraints.maxHeight,size)
        val side=with(LocalDensity.current) { viewport.left.toDp() }
        val below=with(LocalDensity.current) { viewport.top.toDp() }
        val safe=WindowInsets.safeDrawing.asPaddingValues()
        val direction=LocalLayoutDirection.current
        val placement=when {
            side>=52.dp+safe.calculateEndPadding(direction) -> Alignment.CenterEnd
            side>=52.dp+safe.calculateStartPadding(direction) -> Alignment.CenterStart
            below>=52.dp+safe.calculateBottomPadding() -> Alignment.BottomEnd
            else -> Alignment.CenterEnd
        }
        FilledTonalIconButton(open,Modifier.align(placement).safeDrawingPadding().padding(4.dp).size(48.dp)) {
            Icon(Icons.Rounded.Tune,"Quick settings")
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MediaStatus(console:Console,media:DesktopMedia,link:DesktopLink?,showDesktop:()->Unit,dismiss:()->Unit) {
    val gl=media.graphics
    val vk=media.vulkan
    val requestedHz=link?.let {
        if(it.mainRates==null && it.externalRates==null) it.serverRate else it.targetRate
    }
    val shellStats by produceState<CutefishStats?>(null,media) {
        if(media.nativeCutefish) while(true) {
            value=media.readCutefishStats()
            kotlinx.coroutines.delay(1000)
        }
    }
    var appReports by remember(media) { mutableStateOf(emptyList<String>()) }
    val browserReport by produceState<BrowserReport?>(null,media) {
        if(media.browserReports) while(true) {
            value=media.readBrowserReport()
            appReports=media.readApplicationReports()
            kotlinx.coroutines.delay(1000)
        }
    }
    val copyScope=rememberCoroutineScope()
    var launching by remember(media) { mutableStateOf(false) }
    val compareAvailable=link?.wayland==true && media.wayland?.gpuCompositor==true
    val cubeEnabled=link?.ready==true && vk!=null && vk.renderer!="Unavailable" && media.cubeReady && media.demoReady
    val cubeLabel=when {
        media.activeDemo!=MediaAction.CUBE || media.activeCubeMode!=null -> "Show Vulkan cube"
        media.demoRunning -> "Cube running"
        else -> "Starting cube…"
    }
    fun launchCube(compare:Boolean) {
        if(link==null) return
        launching=true
        media.playDemo(link,MediaAction.CUBE,compare)
    }
    LaunchedEffect(launching,media.demoRunning,media.demoReady) {
        if(launching && media.demoRunning) {
            showDesktop()
            dismiss()
        } else if(media.demoReady) launching=false
    }
    val context=LocalContext.current
    AlertDialog(onDismissRequest=dismiss,title={
        Row(verticalAlignment=Alignment.CenterVertically) {
            Text("Session details",Modifier.weight(1f))
            if(link!=null) IconButton({
                copyScope.launch {
                    val stats=media.readCutefishStats()
                    val browser=media.readBrowserReport()
                    val reports=media.readApplicationReports()
                    val copied=runCatching {
                        val version=context.packageManager.getPackageInfo(context.packageName,0).versionName.orEmpty()
                        val report=(listOf(media.testSummary(link.size,version,requestedHz,stats,link.capturePath,browser))+
                            reports+link.rateSummary(includeSelection=true)).joinToString("\n")
                        val clip=android.content.ClipData.newPlainText("Luminux tests",report)
                        context.getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(clip)
                    }.isSuccess
                    if(!copied || android.os.Build.VERSION.SDK_INT<33) {
                        val message=if(copied) "Test results copied" else "Unable to copy results"
                        android.widget.Toast.makeText(context,message,android.widget.Toast.LENGTH_SHORT).show()
                    }
                }
            }) { Icon(Icons.Rounded.ContentCopy,"Copy test results") }
        }
    },
        text={Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(10.dp)){
            if(media.nativeCutefish) {
                Text("Cutefish shell",style=MaterialTheme.typography.titleMedium)
                Text(media.shellSummary(requestedHz))
                shellStats?.let { Text(it.summary(),style=MaterialTheme.typography.bodyMedium) }
                Text("Display statistics · ${link?.capturePath.cutefishSource()}",style=MaterialTheme.typography.bodyMedium)
                Text("The clock is a target. To see the cube and gears, turn off Native Cutefish shell and dock at the next launch.",
                    style=MaterialTheme.typography.bodyMedium)
                HorizontalDivider()
            }
            browserReport?.let {
                Text("Last browser launch · ${it.name}",style=MaterialTheme.typography.titleMedium)
                Text(it.detail,style=MaterialTheme.typography.bodyMedium)
                HorizontalDivider()
            }
            appReports.forEach { Text(it,style=MaterialTheme.typography.bodyMedium) }
            if(console.cutefishInbox!=null) {
                if(console.item.catalogProfile==DesktopProfile.DEBIAN)
                    ManagedRuntime.entries.forEach { RuntimeUpdates(console.item,it) }
                CutefishDeviceControls(console)
                if(console.deviceAccess.hasPermission)
                    OutlinedButton({ console.deviceAccess.revoke() }) { Text("Revoke desktop controls") }
            }
            if(link?.wayland==true) {
                Text(if(media.nativeCutefish) "Outer Wayland compositor" else "Wayland compositor",style=MaterialTheme.typography.titleMedium)
                val wl=media.wayland
                Text(wl?.compositor ?: "Checking compositor…")
                if(wl!=null) Text("Vulkan startup probe · ${wl.api} · ${wl.buffers}",style=MaterialTheme.typography.bodyMedium)
                HorizontalDivider()
            }
            Text(media.probeLabel(if(link?.wayland==true) (media.wayland?.api ?: "Linux")+" Vulkan" else "Linux Vulkan"),style=MaterialTheme.typography.titleMedium)
            media.desktopLabel?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
            media.gpuPath?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
            if(vk!=null) GraphicsStatus(vk) else Text("Checking Vulkan presentation…")
            if(!media.nativeCutefish && vk!=null && vk.renderer!="Unavailable") {
                Text(if(media.wayland?.api=="Native Wayland")
                    "The cube runs for 10 seconds. If native Wayland fails, Luminux retries through Xwayland."
                    else "The cube runs for 10 seconds on the renderer above. It also works on the CPU.",
                    style=MaterialTheme.typography.bodySmall)
                media.demoStatus?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
                if(compareAvailable) {
                    OutlinedButton({ launchCube(false) },enabled=cubeEnabled) {
                        Text(cubeLabel)
                    }
                    Text("The pacing comparison runs three 10-second tests. The cube requests FIFO, Mailbox, then Mailbox with shared memory. Other apps keep their settings.",
                        style=MaterialTheme.typography.bodySmall)
                    media.cubeComparison?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
                }
            }
            HorizontalDivider()
            Text(media.probeLabel(if(link?.wayland==true) "Xwayland OpenGL" else "Linux OpenGL"),style=MaterialTheme.typography.titleMedium)
            if(gl!=null) GraphicsStatus(gl) else Text("Checking the guest renderer…")
            media.gearsStatus?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
            if(media.gearsReady) {
                OutlinedButton({
                    if(link!=null) {
                        launching=true
                        media.playDemo(link,MediaAction.GEARS)
                    }
                },enabled=link?.ready==true && media.demoReady) {
                    Text(when {
                        media.activeDemo!=MediaAction.GEARS -> "Show OpenGL gears"
                        media.demoRunning -> "Gears running"
                        else -> "Starting gears…"
                    })
                }
            } else if(!media.nativeCutefish && gl!=null) Text("Rerun desktop setup to add the OpenGL test.",style=MaterialTheme.typography.bodySmall)
            HorizontalDivider()
            Text("Android display",style=MaterialTheme.typography.titleMedium)
            if(link?.wayland!=true || link.driver!=CANVAS) Text(link?.presentation ?: "Waiting for display…")
            if(link!=null) {
                val summary by produceState(link.rateSummary(),link) {
                    while(true) {
                        kotlinx.coroutines.delay(1000)
                        value=link.rateSummary()
                    }
                }
                Text(summary,style=MaterialTheme.typography.bodyMedium)
                Text(if(media.nativeCutefish) "Cutefish and display FPS limit" else "Desktop FPS limit",style=MaterialTheme.typography.titleSmall)
                val maximum=streamTarget(link.mainRates,link.externalRates,0)
                FlowRow(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                    for(fps in listOf(0,60,90,120)) {
                        FilterChip(selected=link.fpsLimit==fps,onClick={link.fpsLimit=fps},
                            enabled=fps<=maximum,label={Text(if(fps==0) "Auto" else "$fps")})
                    }
                }
                Text("Auto uses the fastest active display. Android can reduce refresh to save power.",
                    style=MaterialTheme.typography.bodySmall)
                SettingSwitch("Show desktop FPS",link.showRate){link.showRate=it}
                Text(if(media.nativeCutefish) "Shows incoming frame updates and the average time between them."
                    else "Shows desktop updates and average time between them. Appears automatically during tests.",style=MaterialTheme.typography.bodySmall)
            }
            if(link!=null) {
                DesktopControlsPanel(link)
                OutlinedButton({
                    dismiss()
                    console.desktopLock.request()
                },enabled=link.ready) { Text("Lock desktop") }
                DockControls(console)
                InstanceStorage(console.item)
                DesktopSharing(console)
                NotificationControl()
            }
            link?.monitor?.let { Text("Monitor · $it") }
            media.runtime?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
            HorizontalDivider()
            Text("Desktop audio",style=MaterialTheme.typography.titleMedium)
            Text(media.audioState)
            media.routeMessage?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
            if(media.audioEnabled) {
                SettingSwitch("Mute audio",media.muted){media.muted=it}
                media.soundStatus?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
                OutlinedButton(media::playTest,enabled=media.ready && !media.muted && !media.testing) {
                    Text(if(media.testing) "Testing sound…" else "Play test sound")
                }
            }
        }},
        confirmButton={
            if(!media.nativeCutefish) Button({ launchCube(compareAvailable) },enabled=cubeEnabled) {
                val mode=media.activeCubeMode
                Text(when {
                    mode!=null -> "Comparing ${mode.ordinal+1} of ${CubeMode.entries.size}"
                    compareAvailable -> "Compare cube pacing"
                    else -> cubeLabel
                })
            }
        },
        dismissButton={ TextButton(dismiss){Text("Done")} })
}

@Composable
private fun ImmersiveDesktop() {
    val activity=LocalActivity.current ?: return
    val view=LocalView.current
    DisposableEffect(activity,view) {
        val controller=WindowCompat.getInsetsController(activity.window,view)
        val previous=controller.systemBarsBehavior
        controller.systemBarsBehavior=WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        controller.hide(WindowInsetsCompat.Type.systemBars())
        onDispose {
            controller.systemBarsBehavior=previous
            controller.show(WindowInsetsCompat.Type.systemBars())
        }
    }
}

@Composable
internal fun EndSessionDialog(console:Console) {
    if(!console.confirmEnd || console.exit!=null || console.ending) return
    fun cancel() { console.confirmEnd=false }
    val warning=when(console.task) {
        Task.DESKTOP -> "All Linux apps in this session will close. Unsaved work will be lost. Your phone will stay on."+
            if(console.store?.busy==true) " Luminux will finish the App Store operation before releasing this installation." else ""
        Task.SHELL -> "Open programs in this terminal will close. Unsaved work may be lost."
        else -> "Interrupting a package operation may require repair."
    }
    val release=console.externalHome
    val guidance=if(release) " Keep the drive connected until Luminux finishes closing Home. Eject it in Android before unplugging." else ""
    AlertDialog(onDismissRequest=::cancel,title={Text(if(release) "End session and release Home?" else "End session?")},
        text={Text(console.item.name+" · "+console.title+"\n\n"+warning+guidance,Modifier.verticalScroll(rememberScrollState()))},
        confirmButton={TextButton(console::stop){Text(if(release) "End and release Home" else "End session",color=colors.error)}},
        dismissButton={TextButton(::cancel){Text("Cancel")}})
}

@Composable
fun Workspace(console:Console) {
    EndSessionDialog(console)
    if(console.ending) {
        BackHandler { Sessions.visible=null }
        Box(Modifier.fillMaxSize().background(colors.background),contentAlignment=Alignment.Center) {
            Column(Modifier.widthIn(max=460.dp).verticalScroll(rememberScrollState()).padding(24.dp),
                horizontalAlignment=Alignment.CenterHorizontally,verticalArrangement=Arrangement.spacedBy(12.dp)) {
                val move=Homes.working[console.item.folder]
                if(move!=null) HomeMoveProgress(console.item,move)
                else {
                    CircularProgressIndicator()
                    Text(if(console.store?.busy==true) "Finishing App Store changes…" else if(console.externalHome) "Closing Home… Keep the drive connected." else "Ending session…",color=colors.onBackground)
                }
                TextButton({Sessions.visible=null}) { Text("Return to desktops") }
            }
        }
        return
    }
    // Remove both AndroidView and the monitor Presentation while locked.
    // Recreating the Activity, redocking or resuming must use the same gate.
    if(console.desktopLock.locked) {
        LockedWorkspace(console)
        return
    }
    var details by rememberSaveable { mutableStateOf(false) }
    val link=console.desktop
    val activity=LocalActivity.current as? MainActivity
    val gate=console.desktopLock
    val request=gate.prompt
    val interactive=activity?.resumed==true && Sessions.visible===console && !details &&
        !console.confirmEnd && !console.bulkOpen && console.exit==null
    if(activity!=null && console.cutefishInbox!=null && console.showDesktop && !console.ending && console.exit==null) {
        DeviceStatus(console,activity,interactive && request==null && link?.ready==true)
    }
    if(interactive && request==null && console.showDesktop && link?.ready==true && console.cutefishInbox?.pending==null)
        DisposableEffect(gate,activity?.resumeEpoch) {
            gate.arm()
            onDispose { gate.disarm() }
        }
    if(request!=null && interactive) LockDesktopPrompt(console,request)
    else if(!details && !console.bulkOpen && console.showDesktop) CutefishServices(console)
    if(request!=null && !interactive) SideEffect { gate.dismiss(request) }
    DisposableEffect(gate) { onDispose { gate.pause() } }
    if(console.bulkOpen && !console.confirmEnd && console.exit==null) {
        BulkDialog(console.item) { console.bulkOpen=false }
    }
    val nativeCutefish=console.media?.nativeCutefish==true
    val ended=console.exit!=null
    val external=monitorPresentation(console)
    val phone=phoneRequired(console.dock.route,external!=null)
    if(!ended && link!=null && console.showDesktop && phone) {
        LocalActivity.current?.window?.let { DesktopRefresh(it,LocalView.current,link,false) }
    }
    fun leave() {
        if(ended) Sessions.live.remove(console.item.folder)
        Sessions.visible=null
    }
    val window=LocalWindowInfo.current.containerSize
    val externalHost=LocalExternalHost.current
    // Only the phone reserves a margin for session buttons. A DeX window
    // gets the entire available desktop even on a 16:9 or 16:10 monitor.
    val margin=with(LocalDensity.current) { ((window.width-window.height*16/9)/2).toDp() }
    val cutefish=console.cutefishInbox!=null
    val stalled=console.cutefishStalled && console.showDesktop && !ended
    val canExpand=phone && !stalled && (cutefish || externalHost || margin>=56.dp) && !ended && console.showDesktop && link?.ready==true
    var controls by remember(console,canExpand,externalHost) { mutableStateOf(false) }
    val immersive=canExpand && !controls
    if((externalHost || cutefish) && canExpand && activity!=null) DisposableEffect(activity,console,externalHost) {
        val host=activity.window
        val previous=checkNotNull(host.callback)
        val shortcut=DesktopShortcut(previous) { controls=!controls }
        host.callback=shortcut
        onDispose { if(host.callback===shortcut) host.callback=previous }
    }
    BackHandler { if(immersive) controls=true else leave() }
    if(immersive) ImmersiveDesktop()
    var screen by remember(console) { mutableStateOf<GuestScreen?>(null) }
    val padding=when {
        !immersive -> Modifier.safeDrawingPadding()
        externalHost -> Modifier.windowInsetsPadding(WindowInsets.captionBar)
        else -> Modifier
    }.imePadding()
    Box(Modifier.fillMaxSize().background(colors.background).then(padding)) {
    Column(Modifier.fillMaxSize()) {
        val bar=if(immersive) Modifier.height(0.dp) else Modifier.padding(4.dp)
        Row(Modifier.fillMaxWidth().then(bar),verticalAlignment=Alignment.CenterVertically){
            if(!immersive) {
                IconButton({leave()}) {Icon(Icons.Rounded.ArrowBack,"Minimize session",tint=colors.onSurface)}
                Column(Modifier.weight(1f)){
                    Text(console.item.name,maxLines=1,overflow=TextOverflow.Ellipsis,color=colors.onSurface,fontWeight=FontWeight.Bold)
                    val runtime=when(console.task) {
                        Task.REFRESH,Task.SETUP,Task.INSTALL -> "${console.mode.label} maintenance"
                        else -> console.mode.label
                    }
                    Text(if(ended) "Exit ${console.exit}" else console.title+" · "+runtime,
                        style=MaterialTheme.typography.labelMedium,color=colors.onSurfaceVariant)
                }
                if(phone && !ended && console.showDesktop && link?.ready==true && !LocalPhysicalKeyboard.current) {
                    IconButton({screen?.showKeyboard()}) { Icon(Icons.Rounded.Keyboard,"Show keyboard",tint=colors.onSurface) }
                }
                if(canExpand) IconButton({controls=false}) {Icon(Icons.Rounded.Fullscreen,"Full screen",tint=colors.onSurface)}
                if(link!=null&&!ended) GraphicsButton(nativeCutefish) { details=true }
            }
            if(!immersive && !ended && link?.ready==true && LocalMonitor.current!=null) {
                val attached=external!=null
                IconButton({console.dock.choose(if(attached) OutputRoute.PHONE else OutputRoute.BOTH)}) {
                    Icon(Icons.Rounded.Cast,if(attached) "Disconnect monitor" else "Show on monitor",
                        tint=if(attached) colors.primary else colors.onSurface)
                }
            }
            if(!immersive) {
                if(link!=null&&!ended) TextButton({console.showDesktop=!console.showDesktop}) {Text(if(console.showDesktop)"Log" else "Display")}
                TextButton({if(ended) leave() else console.confirmEnd=true}){Text(if(ended)"Done" else "Stop")}
            }
        }
        if(stalled) {
            Text("Cutefish stopped updating. You can wait for it to recover or tap Stop to end the session. Unsaved work may be lost if you stop.",
                Modifier.padding(horizontal=12.dp,vertical=6.dp),style=MaterialTheme.typography.bodyMedium,color=colors.onSurface)
        }
        if(console.exit==0 && console.task==Task.SETUP) {
            val choice=rememberHomeChoice(console.item)
            if((choice.live || isPortable(choice.token)) && choice.pending==null && choice.error==null) {
                Text("Setup finished. Done closes this log. Before unplugging the drive, close any other sessions using it and eject it in Android.",
                    Modifier.padding(12.dp),style=MaterialTheme.typography.bodyMedium,color=colors.onSurface)
            }
        }
        val graphicsFailure=console.graphicsFailure
        if(graphicsFailure!=null) {
            Text(graphicsFailure,Modifier.padding(12.dp),color=colors.onSurface)
        } else if(ended && console.exit!=0 && console.mode==Mode.CHROOT && link!=null) {
            Text(if(console.externalHome) "Native chroot stopped. Check the log below and reconnect the original Home drive before retrying."
                else "Native chroot stopped. Check the log below for the cause. To use this installation without root, tap Done and choose PRoot compatibility mode when you start the desktop.",
                Modifier.padding(12.dp),color=colors.onSurface)
        }
        if(link!=null && console.showDesktop) {
            if(!phone && external!=null) {
                Box(Modifier.fillMaxWidth().weight(1f)) { MonitorConsole(console,external) }
            } else if(!link.ready) Box(Modifier.weight(1f).fillMaxWidth(),contentAlignment=Alignment.Center){
                Text(link.message,Modifier.padding(20.dp),color=colors.onSurface)
            } else key(link.size) { AndroidView(factory={ GuestScreen(it,link).apply {screen=this; requestFocus()} },
                onReset=null,onRelease={if(screen===it) screen=null},
                modifier=Modifier.weight(1f).fillMaxWidth(),update={
                    it.fillOutput=externalHost && console.dock.fillExternal
                    it.onTopEdge=if(externalHost && !cutefish && immersive) ({ controls=true }) else null
                    link.revision
                    it.refresh()
                }) }
        } else {
            DisposableEffect(console) { onDispose {console.terminal=null} }
            AndroidView(factory={ console.attach(it) },modifier=Modifier.fillMaxWidth().weight(1f).background(Color.Black))
            if (!ended) Row(Modifier.horizontalScroll(rememberScrollState()).padding(4.dp),
                horizontalArrangement=Arrangement.spacedBy(4.dp)) {
                listOf("Esc" to "\u001b","Tab" to "\t","Ctrl+C" to "\u0003","Ctrl+D" to "\u0004",
                    "↑" to "\u001b[A","↓" to "\u001b[B","←" to "\u001b[D","→" to "\u001b[C").forEach { (label,code)->
                    FilledTonalButton({console.send(code)},contentPadding=PaddingValues(horizontal=12.dp),
                        shape=RoundedCornerShape(15.dp)){Text(label)}
                }
            }
        }
    }
        if(phone && link!=null && console.showDesktop && link.ready &&
            (link.showRate || console.media?.demoRunning==true)) {
            val rate by produceState("Sampling…",link) {
                while(true) {
                    value=link.rate.label(System.nanoTime())
                    kotlinx.coroutines.delay(400)
                }
            }
            Surface(Modifier.align(Alignment.TopCenter).padding(top=if(immersive) 10.dp else 62.dp),
                shape=RoundedCornerShape(20.dp),color=Color.Black.copy(alpha=.8f)) {
                val source=when {
                    !nativeCutefish -> "Desktop"
                    link.capturePath==WaylandCapturePath.CUTEFISH_DIRECT -> "Cutefish"
                    else -> "Outer display"
                }
                Text("$source · $rate",Modifier.padding(horizontal=14.dp,vertical=6.dp),
                    color=Color.White,style=MaterialTheme.typography.labelMedium)
            }
        }
        if(immersive && !externalHost && cutefish && link!=null) {
            CutefishQuickSettings(link.size) { controls=true }
        } else if(immersive && !externalHost && !cutefish) {
            Column(Modifier.align(Alignment.CenterEnd).width(margin).verticalScroll(rememberScrollState()),
                horizontalAlignment=Alignment.CenterHorizontally,verticalArrangement=Arrangement.spacedBy(12.dp)) {
                FilledTonalIconButton({controls=true},Modifier.size(48.dp)) {
                    Icon(Icons.Rounded.ArrowBack,"Show session controls")
                }
                if(!LocalPhysicalKeyboard.current) {
                    FilledTonalIconButton({screen?.showKeyboard()},Modifier.size(48.dp)) {
                        Icon(Icons.Rounded.Keyboard,"Show keyboard")
                    }
                }
                GraphicsButton(nativeCutefish) { details=true }
                FilledTonalIconButton({console.confirmEnd=true},Modifier.size(48.dp)) {
                    Icon(Icons.Rounded.PowerSettingsNew,"End session")
                }
            }
        }
    }
    if(details && !console.bulkOpen && !ended && !console.confirmEnd) console.media?.let {
        MediaStatus(console,it,link,showDesktop={console.showDesktop=true},dismiss={details=false})
    }
}
