// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.NotificationManager
import android.app.Presentation
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.hardware.display.DisplayManager
import android.os.Build
import android.provider.Settings
import android.view.Display
import android.view.View
import android.view.WindowManager
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.dp

internal const val DOCK_SYSTEM="dock-system"
internal const val DOCK_MODE="dock-mode"
internal enum class OutputRoute(val title:String) {
    PHONE("Phone"), BOTH("Both"), MONITOR("Monitor")
}

internal fun phoneRequired(route:OutputRoute,monitorActive:Boolean)=
    route!=OutputRoute.MONITOR || !monitorActive

// Keep the request with the session. Attached views only live as long as the
// current activity and are recreated when a monitor changes resolution.
internal class DockState(enabled:Boolean) {
    var route by mutableStateOf(if(enabled) OutputRoute.BOTH else OutputRoute.PHONE)
    var active by mutableStateOf(false)
    var failed by mutableStateOf(false)
    var retry by mutableIntStateOf(0)
    fun choose(output:OutputRoute) {
        route=output
        if(failed) retry++
        failed=false
    }
}

internal data class Monitor(val display:Display,val width:Int,val height:Int)
internal val LocalMonitor=staticCompositionLocalOf<Monitor?> { null }

@Composable
internal fun rememberMonitor():Monitor? {
    val context=LocalContext.current
    val source=LocalView.current
    val manager=remember(context) { context.getSystemService(DisplayManager::class.java) }
    var monitor by remember(manager) { mutableStateOf<Monitor?>(null) }
    DisposableEffect(manager,source) {
        val listener=object:DisplayManager.DisplayListener,View.OnAttachStateChangeListener {
            fun update() {
                val self=source.display?.displayId ?: Display.DEFAULT_DISPLAY
                val displays=manager.getDisplays(DisplayManager.DISPLAY_CATEGORY_PRESENTATION)
                    .filter { it.isValid && it.displayId!=self }
                val chosen=displays.firstOrNull { it.displayId==monitor?.display?.displayId } ?: displays.firstOrNull()
                monitor=chosen?.let {
                    val mode=it.mode
                    Monitor(it,mode.physicalWidth,mode.physicalHeight)
                }
            }
            override fun onDisplayChanged(id:Int)=update()
            override fun onDisplayRemoved(id:Int)=update()
            override fun onDisplayAdded(id:Int)=update()
            override fun onViewAttachedToWindow(view:View)=update()
            override fun onViewDetachedFromWindow(view:View) {}
        }
        manager.registerDisplayListener(listener,null)
        source.addOnAttachStateChangeListener(listener)
        listener.update()
        onDispose {
            source.removeOnAttachStateChangeListener(listener)
            manager.unregisterDisplayListener(listener)
        }
    }
    return monitor
}

internal fun dockOptions(item:Installed,prefs:SharedPreferences,refresh:Int):LaunchOptions? {
    val id=item.folder.name
    if(prefs.getString(DOCK_SYSTEM,null)!=id) return null
    val mode=Mode.entries.firstOrNull { it.name==prefs.getString(DOCK_MODE,null) } ?: return null
    if(mode==Mode.CHROOT && item.mode!=Mode.CHROOT) return null
    val resolution=Resolution.entries.firstOrNull { it.name==prefs.getString("resolution-"+id,null) } ?: return null
    val environment=prefs.getString("dock-environment-$id",DesktopEnvironment.LXQT.name)
        .let { value -> DesktopEnvironment.entries.firstOrNull { it.name==value } } ?: return null
    val savedProfile=prefs.getString("dock-profile-$id",null)
    val profile=item.desktopProfile(DesktopProfile.entries.firstOrNull { it.name==savedProfile }) ?: return null
    if(environment !in profile.environments) return null
    if(savedProfile!=null && savedProfile!=profile.name) return null
    if(item.catalogProfile==null && prefs.getString("profile-$id",null)!=profile.name) return null
    val wayland=profile.waylandAvailable(environment) &&
        (environment==DesktopEnvironment.CUTEFISH || prefs.getBoolean("wayland-"+id,false))
    val direct=if(wayland) prefs.getBoolean("hardwareFrames-$id",true)
        else prefs.getBoolean("x11HardwareFrames-$id",false)
    return LaunchOptions(mode,resolution.standard,prefs.getBoolean("audio-"+id,true),
        prefs.getBoolean("gpu-"+id,false),prefs.getBoolean("zink-"+id,true),refresh,
        wayland,direct,
        profile.musl && prefs.getBoolean("vkCompositor-"+id,false),environment,profile.takeIf { item.catalogProfile==null },
        nativeCutefish=environment==DesktopEnvironment.CUTEFISH && prefs.getBoolean(nativeCutefishKey(id),false),
        cutefishDirect=prefs.getBoolean(cutefishDirectKey(id),true))
}

// A display callback must never start a root process or a background activity.
// Consume each connection once, even after dismissing a log or rotating.
@Composable
internal fun DockLaunch(installer:Installer,home:Boolean) {
    val monitor=LocalMonitor.current
    val activity=LocalActivity.current as? MainActivity ?: return
    val resumed=activity.resumed
    val view=LocalView.current
    val sessions=Sessions.visible
    val id=monitor?.display?.displayId
    var handled by rememberSaveable { mutableStateOf<Int?>(null) }
    var confirmation by remember(id) { mutableStateOf<Installed?>(null) }
    val prefs=remember(activity){activity.getSharedPreferences("desktops",Context.MODE_PRIVATE)}
    val allowed=home && sessions==null && !Sessions.opening && installer.status==null && Sessions.failure==null
    fun options(item:Installed)=dockOptions(item,prefs,streamTarget(view.display?.rates(),
        monitor?.display?.takeIf { it.isValid }?.rates(),0))
    LaunchedEffect(id,resumed,installer.installed,allowed) {
        if(id==null) { handled=null; return@LaunchedEffect }
        if(!resumed || handled==id || installer.installed.isEmpty()) return@LaunchedEffect
        handled=id
        if(!allowed) return@LaunchedEffect
        val saved=prefs.getString(DOCK_SYSTEM,null)
        val item=installer.installed.firstOrNull { it.folder.name==saved } ?: return@LaunchedEffect
        val existing=Sessions.live[item.folder]
        if(existing!=null) {
            if(existing.desktop!=null && existing.exit==null && !existing.ending &&
                existing.dock.route!=OutputRoute.PHONE) Sessions.visible=existing
            return@LaunchedEffect
        }
        val plan=options(item) ?: return@LaunchedEffect
        if(plan.mode==Mode.CHROOT) confirmation=item
        else Sessions.open(activity,item,Task.DESKTOP,options=plan)
    }
    val item=confirmation ?: return
    if(!allowed || monitor==null) return
    AlertDialog(onDismissRequest={confirmation=null},title={Text("Start on monitor?")},
        text={Text("${item.name} uses native chroot. Starting it will request Android root access.")},
        dismissButton={TextButton({confirmation=null}) { Text("Cancel") }},
        confirmButton={Button({
            confirmation=null
            if(resumed && monitor.display.isValid) options(item)?.let {
                Sessions.open(activity,item,Task.DESKTOP,options=it)
            }
        }) {Text("Start desktop")}})
}

@Composable
internal fun MonitorPresentation(console:Console):GuestScreen? {
    val link=console.desktop ?: return null
    val dock=console.dock
    val context=LocalContext.current
    val monitor=LocalMonitor.current ?: return null
    if(!link.ready || dock.route==OutputRoute.PHONE || console.exit!=null) return null
    val panel=remember(context,monitor,dock.retry,link.size) {
        runCatching { Presentation(context,monitor.display) }.getOrNull()
    }
    if(panel==null) {
        SideEffect { dock.failed=true }
        return null
    }
    val view=remember(panel,link) { GuestScreen(panel.context,link,true) }
    DisposableEffect(panel,view) {
        var disposed=false
        val attached=runCatching {
            panel.setOnDismissListener {
                if(!disposed) {
                    dock.active=false
                    dock.failed=monitor.display.isValid
                    link.monitor=null
                }
            }
            panel.setContentView(view)
            panel.window?.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            panel.show()
            view.requestFocus()
            panel.isShowing
        }.getOrDefault(false)
        dock.active=attached
        dock.failed=!attached
        onDispose {
            disposed=true
            dock.active=false
            dock.failed=false
            link.monitor=null
            panel.setOnDismissListener(null)
            runCatching { panel.dismiss() }
        }
    }
    if(!dock.active) return null
    panel.window?.let { DesktopRefresh(it,view,link,true) }
    LaunchedEffect(view) { snapshotFlow { link.revision }.collect { view.refresh() } }
    LaunchedEffect(view) { snapshotFlow { link.cursor }.collect { view.invalidate() } }
    LaunchedEffect(view) { snapshotFlow { link.motion }.collect { view.invalidate() } }
    return view
}

@Composable
internal fun DockControls(console:Console) {
    val dock=console.dock
    val monitor=LocalMonitor.current
    Text("Desktop screens",style=MaterialTheme.typography.titleSmall)
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement=Arrangement.spacedBy(8.dp)) {
        for(option in OutputRoute.entries) {
            FilterChip(dock.route==option,{dock.choose(option)},label={Text(option.title)})
        }
    }
    val link=console.desktop
    if(link!=null && monitor!=null) {
        fun choices(rates:OutputRates)=rates.supported.map { kotlin.math.round(it).toInt() }.distinct()
        for(isExternal in listOf(false,true)) {
            val rates=(if(isExternal) link.externalRates else link.mainRates) ?: continue
            val current=if(isExternal) link.monitorHz else link.phoneHz
            Text(if(isExternal) "Monitor refresh" else "Phone refresh",style=MaterialTheme.typography.titleSmall)
            Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                for(hz in listOf(0)+choices(rates)) {
                    FilterChip(current==hz,{
                        if(isExternal) link.monitorHz=hz else link.phoneHz=hz
                    },label={Text(if(hz==0) "Follow desktop" else "$hz Hz")})
                }
            }
        }
    }
    Text(when {
        monitor==null -> "No monitor connected. The phone stays available until you connect one."
        dock.failed -> "Monitor unavailable. Select the screen again to retry."
        dock.active -> "${monitor.width} × ${monitor.height} monitor · One shared Linux desktop"
        else -> "Monitor detected. Choose Both or Monitor to show this desktop."
    },style=MaterialTheme.typography.bodySmall)
}

@Composable
internal fun MonitorConsole(console:Console,external:GuestScreen) {
    // Forward physical keys even when Android routes them to the phone.
    Box(Modifier.fillMaxSize(),contentAlignment=Alignment.Center) {
        androidx.compose.ui.viewinterop.AndroidView(factory={ ctx ->
            View(ctx).apply {
                isFocusableInTouchMode=true
                isFocusable=true
                requestFocus()
            }
        }, update={ view ->
            view.setOnKeyListener { _,code,event ->
                if(code==android.view.KeyEvent.KEYCODE_BACK) false else external.dispatchKeyEvent(event)
            }
        })
        Column(horizontalAlignment=Alignment.CenterHorizontally,verticalArrangement=Arrangement.spacedBy(12.dp)) {
            Text("Desktop on monitor",style=MaterialTheme.typography.titleLarge,color=colors.onSurface)
            Button({console.dock.choose(OutputRoute.BOTH)}) { Text("Also show on phone") }
            OutlinedButton({console.dock.choose(OutputRoute.PHONE)}) { Text("Move back to phone") }
        }
    }
}

@Composable
internal fun NotificationControl() {
    val activity=LocalActivity.current as? MainActivity ?: return
    val manager=activity.getSystemService(NotificationManager::class.java)
    var asked by rememberSaveable { mutableStateOf(false) }
    var enabled by remember { mutableStateOf(manager.areNotificationsEnabled()) }
    val permission=rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        asked=true
        enabled=manager.areNotificationsEnabled()
    }
    LaunchedEffect(activity.resumed) { if(activity.resumed) enabled=manager.areNotificationsEnabled() }
    if(!enabled) OutlinedButton({
        if(Build.VERSION.SDK_INT>=33 && !asked) permission.launch(android.Manifest.permission.POST_NOTIFICATIONS)
        else runCatching {
            activity.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE,activity.packageName))
        }
    }) { Text("Enable resume notification") }
}
