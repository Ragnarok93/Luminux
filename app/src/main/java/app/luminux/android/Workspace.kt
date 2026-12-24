package app.luminux.android

import android.app.Presentation
import android.content.Context
import android.hardware.display.DisplayManager
import android.view.Display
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
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.ui.*
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView

@Composable
private fun SettingSwitch(title:String,checked:Boolean,onChange:(Boolean)->Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min=48.dp)
        .toggleable(checked,role=Role.Switch,onValueChange=onChange),
        verticalAlignment=Alignment.CenterVertically) {
        Text(title,Modifier.weight(1f),fontWeight=FontWeight.Medium)
        Switch(checked,null)
    }
}

@Composable
fun SystemSheet(item:Installed, dismiss:()->Unit, check:()->Unit) {
    val context=LocalContext.current
    val session=Sessions.live[item.folder]
    val alpine=item.digest==images.first().sha
    val known=images.any { it.sha==item.digest }
    val prefs=remember(context){context.getSharedPreferences("desktops",Context.MODE_PRIVATE)}
    val keyName="resolution-"+item.folder.name
    var driver by rememberSaveable(keyName){ mutableStateOf(savedDriver(context,item)) }
    var resolution by rememberSaveable(keyName) {
        mutableStateOf(Resolution.entries.find {it.name==prefs.getString(keyName,null)} ?: Resolution.HD)
    }
    var match by rememberSaveable(keyName){ mutableStateOf(prefs.getBoolean("match-"+item.folder.name,true)) }
    val window=LocalWindowInfo.current.containerSize
    val size=resolution.forWindow(window.width,window.height,match)
    var audio by rememberSaveable(keyName){ mutableStateOf(prefs.getBoolean("audio-"+item.folder.name,true)) }
    var gpu by rememberSaveable(keyName){ mutableStateOf(false) }
    var mode by rememberSaveable(keyName){ mutableStateOf(item.mode) }
    var names by remember { mutableStateOf("") }
    var action by rememberSaveable(keyName) { mutableStateOf<Task?>(null) }
    fun open(task:Task) {
        dismiss()
        if(task==Task.DESKTOP) prefs.edit().putString(keyName,resolution.name)
            .putBoolean("audio-"+item.folder.name,audio).putBoolean("match-"+item.folder.name,match).apply()
        Sessions.open(context,item,task,names,LaunchOptions(mode,size,audio,gpu))
    }
    val selected=action
    val valid=selected!=Task.INSTALL || runCatching { packages(alpine,names) }.isSuccess
    fun back() { if(selected==null) dismiss() else action=null }
    BackHandler { back() }
    Box(Modifier.fillMaxSize().imePadding().padding(horizontal=18.dp,vertical=8.dp),
        contentAlignment=Alignment.TopCenter) {
      Surface(Modifier.widthIn(max=520.dp).fillMaxWidth(),shape=RoundedCornerShape(28.dp),
          color=colors.surfaceContainer) {
        Column(Modifier.padding(20.dp), verticalArrangement=Arrangement.spacedBy(14.dp)) {
          Row(verticalAlignment=Alignment.CenterVertically) {
              IconButton({back()}) { Icon(Icons.Rounded.ArrowBack,"Back") }
              Text(selected?.title ?: item.name,style=MaterialTheme.typography.titleLarge)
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
                        Text(if(mode==Mode.CHROOT) "Root sets up private mounts. LXQt runs as the app user. If the kernel lacks private process IDs, Linux shares Android’s process IDs."
                            else "PRoot will use this chroot installation’s files without Android root. Your terminal stays in chroot.")
                    } else Text("LXQt runs in PRoot without Android root.")
                    Text("Resolution",style=MaterialTheme.typography.titleMedium)
                    Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                        Resolution.entries.forEach { size ->
                            FilterChip(resolution==size,{resolution=size},label={Text("${size.height}p")})
                        }
                    }
                    SettingSwitch("Match landscape screen",match){match=it}
                    Text("${size.width} × ${size.height}  ·  "+if(gpu) "GPU requested" else "Software rendering")
                    Text("Landscape opens full screen. Press Back for controls. Turn off screen matching for a 16∶9 monitor.",style=MaterialTheme.typography.bodyMedium)
                    HorizontalDivider()
                    SettingSwitch("Desktop audio",audio){audio=it}
                    SettingSwitch("Try GPU acceleration",gpu){gpu=it}
                    if(gpu) Text("Shares one accessible GPU device with Linux. Luminux tests Turnip on Adreno or RADV on Xclipse. Vulkan and OpenGL can fall back to software separately.",style=MaterialTheme.typography.bodyMedium)
                    Text("Upgrading an existing desktop? Run Install LXQt once to add Vulkan tools.",style=MaterialTheme.typography.bodyMedium)
                } else {
                    Text("Use PRoot maintenance on this installation. Package scripts can change Linux files but run without Android root. Keep the app open until finished.")
                    if(item.mode==Mode.CHROOT) Text("Your normal terminal stays in chroot. This operation uses the same files in PRoot.",fontWeight=FontWeight.Medium)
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
                if(selected==Task.SETUP) Text("Installs or updates LXQt, TigerVNC, PulseAudio, Mesa and Vulkan tools. Allow at least 1 GiB free.")
            } else {
                Text(item.mode.label+"  ·  Internal storage  ·  "+item.folder.name.takeLast(6))
                DriverPicker(driver,alpine){
                    prefs.edit().putString(driverKey(item),it).apply()
                    driver=it
                }
                if(session!=null) {
                    Text(if(session.exit==null) "Active · "+session.task.title else "Finished · Exit ${session.exit}")
                    Button({dismiss();Sessions.visible=session},Modifier.fillMaxWidth()){
                        Text(if(session.exit==null) "Resume session" else "View result")
                    }
                } else {
                    if(item.mode==Mode.CHROOT) Text("Opening the shell requests root to enter the filesystem, then runs as the app user.")
                    Button({open(Task.SHELL)},Modifier.fillMaxWidth()){Text("Open terminal")}
                    if(known){
                        OutlinedButton({action=Task.REFRESH},Modifier.fillMaxWidth()){Text("Refresh packages")}
                        OutlinedButton({action=Task.INSTALL},Modifier.fillMaxWidth()){Text("Install packages")}
                    }
                    if(alpine){
                        HorizontalDivider()
                        Text("LXQt desktop · Experimental",fontWeight=FontWeight.SemiBold)
                        OutlinedButton({action=Task.SETUP},Modifier.fillMaxWidth()){Text("Install LXQt")}
                        Button({action=Task.DESKTOP},Modifier.fillMaxWidth()){Text("Start LXQt")}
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
                  Button({open(selected)},enabled=valid){Text("Continue")}
              }
          }
        }
      }
    }
}

@Composable
private fun ExternalScreen(link:DesktopLink,controls:Boolean) {
    val ctx=LocalContext.current
    val manager=remember(ctx){ctx.getSystemService(DisplayManager::class.java)}
    var display by remember { mutableStateOf<Display?>(null) }
    var mirror by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    DisposableEffect(manager) {
        val listener=object:DisplayManager.DisplayListener {
            fun sync(){ display=manager.getDisplays(DisplayManager.DISPLAY_CATEGORY_PRESENTATION).firstOrNull() }
            override fun onDisplayAdded(id:Int)=sync()
            override fun onDisplayRemoved(id:Int)=sync()
            override fun onDisplayChanged(id:Int)=sync()
        }
        listener.sync()
        manager.registerDisplayListener(listener,null)
        onDispose { manager.unregisterDisplayListener(listener) }
    }
    val screen=display ?: return
    if(controls) IconButton({mirror=!mirror;failed=false}) {
        Icon(Icons.Rounded.Cast,if(mirror) "Disconnect monitor" else "Show on monitor",
            tint=if(mirror)colors.primary else colors.onSurface)
    }
    if(mirror) {
        val panel=remember(ctx,screen){Presentation(ctx,screen)}
        val view=remember(panel){GuestScreen(panel.context,link,true)}
        LaunchedEffect(view) { snapshotFlow { link.revision }.collect { view.refresh() } }
        LaunchedEffect(view,link) { snapshotFlow { link.motion }.collect { view.invalidate() } }
        DisposableEffect(panel) {
        runCatching {
            panel.setContentView(view)
            panel.show()
        }.onFailure { mirror=false;failed=true }
        onDispose { panel.dismiss() }
        }
    }
    if(controls && failed) Text("Unavailable")
}

@Composable
private fun GraphicsStatus(report:GraphicsReport) {
    Text(report.verdict,style=MaterialTheme.typography.titleSmall,
        color=if(report.hardware) colors.primary else colors.onSurfaceVariant)
    Text(report.renderer)
    Text(report.detail,style=MaterialTheme.typography.bodyMedium)
}

@Composable
private fun MediaStatus(media:DesktopMedia,link:DesktopLink?,dismiss:()->Unit) {
    val gl=media.graphics
    AlertDialog(onDismissRequest=dismiss,title={Text("Session details")},
        text={Column(Modifier.verticalScroll(rememberScrollState()),verticalArrangement=Arrangement.spacedBy(10.dp)){
            media.runtime?.let { Text(it,style=MaterialTheme.typography.bodyMedium) }
            Text("Android display",style=MaterialTheme.typography.titleMedium)
            Text(link?.presentation ?: "Waiting for display…")
            link?.monitor?.let { Text("Monitor · $it") }
            HorizontalDivider()
            Text("Linux Vulkan",style=MaterialTheme.typography.titleMedium)
            val vk=media.vulkan
            if(vk!=null) GraphicsStatus(vk) else Text("Checking Vulkan presentation…")
            if(vk!=null && vk.renderer!="Unavailable") {
                Text("The cube runs for 10 seconds on the renderer above. It also works on the CPU.",
                    style=MaterialTheme.typography.bodySmall)
                OutlinedButton({media.playCube();dismiss()},enabled=media.demoReady){Text("Show Vulkan cube")}
                if(media.demoError) Text("Demo unavailable. Check the session log.")
            }
            HorizontalDivider()
            Text("Linux OpenGL",style=MaterialTheme.typography.titleMedium)
            if(gl!=null) GraphicsStatus(gl) else Text("Checking the guest renderer…")
            HorizontalDivider()
            Text("Desktop audio",style=MaterialTheme.typography.titleMedium)
            Text(if(media.muted) "Muted" else media.audioState)
            if(media.audioEnabled) {
                SettingSwitch("Mute audio",media.muted){media.muted=it}
                OutlinedButton(media::playTest,enabled=media.ready && !media.muted) { Text("Play test sound") }
                if(media.testError) Text("Test unavailable. Check Log or update LXQt.")
            }
        }},
        confirmButton={ TextButton(dismiss){Text("Done")} })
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
fun Workspace(console:Console) {
    var askStop by remember {mutableStateOf(false)}
    var details by remember { mutableStateOf(false) }
    val link=console.desktop
    val ended=console.exit!=null
    fun leave() {
        if(ended) Sessions.live.remove(console.item.folder)
        Sessions.visible=null
    }
    val window=LocalWindowInfo.current.containerSize
    val landscape=window.width>window.height
    val canExpand=landscape && !ended && console.showDesktop && link?.frame!=null
    var controls by remember(console,canExpand) { mutableStateOf(false) }
    val immersive=canExpand && !controls
    BackHandler { if(immersive) controls=true else leave() }
    if(immersive) ImmersiveDesktop()
    var screen by remember(console) { mutableStateOf<GuestScreen?>(null) }
    val padding=if(immersive) Modifier.imePadding() else Modifier.safeDrawingPadding().imePadding()
    Column(Modifier.fillMaxSize().background(colors.background).then(padding)) {
        val bar=if(immersive) Modifier.height(0.dp) else Modifier.padding(4.dp)
        Row(Modifier.fillMaxWidth().then(bar),verticalAlignment=Alignment.CenterVertically){
            if(!immersive) {
                IconButton({leave()}) {Icon(Icons.Rounded.ArrowBack,"Minimize session",tint=colors.onSurface)}
                Column(Modifier.weight(1f)){
                    Text(console.item.name,maxLines=1,overflow=TextOverflow.Ellipsis,color=colors.onSurface,fontWeight=FontWeight.Bold)
                    Text(if(ended) "Exit ${console.exit}" else console.task.title+" · "+console.mode.label,
                        style=MaterialTheme.typography.labelMedium,color=colors.onSurfaceVariant)
                }
                if(!ended && console.showDesktop && link?.frame!=null && !LocalPhysicalKeyboard.current) {
                    IconButton({screen?.showKeyboard()}) { Icon(Icons.Rounded.Keyboard,"Show keyboard",tint=colors.onSurface) }
                }
                if(canExpand) IconButton({controls=false}) {Icon(Icons.Rounded.Fullscreen,"Full screen",tint=colors.onSurface)}
                if(link!=null&&!ended) IconButton({details=true}) { Icon(Icons.Rounded.Tune,"Session details",tint=colors.onSurface) }
            }
            // Keep an active monitor presentation alive while the phone toolbar is hidden.
            if(!ended && link!=null && link.frame!=null) ExternalScreen(link,!immersive)
            if(!immersive) {
                if(link!=null&&!ended) TextButton({console.showDesktop=!console.showDesktop}) {Text(if(console.showDesktop)"Log" else "Display")}
                TextButton({if(ended) leave() else askStop=true}){Text(if(ended)"Done" else "Stop")}
            }
        }
        if(ended && console.exit!=0 && console.mode==Mode.CHROOT && link!=null) {
            Text("Native chroot stopped. Check the log below for the cause. To use this installation without root, tap Done and choose PRoot compatibility mode when you start LXQt.",
                Modifier.padding(12.dp),color=colors.onSurface)
        }
        if(link!=null && console.showDesktop) {
            if(link.frame==null) Box(Modifier.weight(1f).fillMaxWidth(),contentAlignment=Alignment.Center){
                Text(link.message,Modifier.padding(20.dp),color=colors.onSurface)
            } else AndroidView(factory={ GuestScreen(it,link).apply {screen=this; requestFocus()} },
                onReset=null,onRelease={if(screen===it) screen=null},
                modifier=Modifier.weight(1f).fillMaxWidth(),update={link.revision;it.refresh()})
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
    if(details && !ended) console.media?.let { MediaStatus(it,link) { details=false } }
    if(askStop) AlertDialog(onDismissRequest={askStop=false},title={Text("Stop session?")},
        text={Text("Unsaved work may be lost. Interrupting a package installation may require repair. Use Back to leave it running.")},
        confirmButton={TextButton({askStop=false;console.stop()}){Text("Stop")}},
        dismissButton={TextButton({askStop=false}){Text("Cancel")}})
}
