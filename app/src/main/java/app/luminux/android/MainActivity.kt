package app.luminux.android

import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.lifecycle.viewmodel.compose.viewModel
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.*
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat

class MainActivity : ComponentActivity() {
    internal var resumed by mutableStateOf(false)
        private set
    internal var resumeEpoch by mutableIntStateOf(0)
        private set
    override fun onResume() {
        super.onResume()
        resumeEpoch++
        resumed=true
    }
    override fun onPause() {
        resumed=false
        Sessions.visible?.pauseRequests()
        super.onPause()
    }
    override fun onNewIntent(intent:android.content.Intent) {
        super.onNewIntent(intent)
        if(intent.action==SessionService.RESUME) Sessions.resume()
    }
    private val keyboards by lazy { KeyboardMonitor(window) }
    override fun onStart() {
        super.onStart()
        keyboards.start()
    }
    override fun onStop() {
        keyboards.stop()
        super.onStop()
    }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if(savedInstanceState==null && intent.action==SessionService.RESUME) Sessions.resume()
        setContent {
            val displays=rememberDesktopDisplays()
            CompositionLocalProvider(LocalPhysicalKeyboard provides keyboards.connected, LocalMonitor provides displays.monitor,
                LocalExternalHost provides displays.hostExternal) { Luminux() }
        }
    }
}

private val destinations = listOf(
    "Desktops" to Icons.Rounded.DesktopWindows,
    "Catalog" to Icons.Rounded.Widgets,
    "Settings" to Icons.Rounded.Settings
)
private val day = lightColorScheme(
    primary = Color(0xFF6145C9), onPrimary = Color.White,
    primaryContainer = Color(0xFFE9E1FF), onPrimaryContainer = Color(0xFF382484),
    secondaryContainer = Color(0xFFE7DFFF), onSecondaryContainer = Color(0xFF412C99),
    background = Color(0xFFF6F5FA), surface = Color.White,
    surfaceContainer = Color(0xFFF0EEF7), surfaceContainerLow = Color.White,
    surfaceContainerHigh = Color(0xFFECEAF4), onSurface = Color(0xFF1D1B29),
    onSurfaceVariant = Color(0xFF615E71), outlineVariant = Color(0xFFE5E2EC)
)
private val night = darkColorScheme(
    primary = Color(0xFFC9B8FF), onPrimary = Color(0xFF311A77),
    primaryContainer = Color(0xFF432D86), onPrimaryContainer = Color(0xFFE9DFFF),
    secondaryContainer = Color(0xFF4A3880), onSecondaryContainer = Color(0xFFF2EFFF),
    background = Color(0xFF111016), surface = Color(0xFF1F1E26),
    surfaceContainer = Color(0xFF282632), surfaceContainerLow = Color(0xFF1F1E26),
    surfaceContainerHigh = Color(0xFF302E3A), onSurface = Color(0xFFF5F2FF),
    onSurfaceVariant = Color(0xFFC5C0D5), outlineVariant = Color(0xFF393644)
)
val colors: ColorScheme @Composable get() = MaterialTheme.colorScheme

@OptIn(ExperimentalMaterial3ExpressiveApi::class)
@Composable
fun Luminux(installer: Installer = viewModel()) {
    var page by rememberSaveable { mutableIntStateOf(0) }
    var theme by rememberSaveable { mutableIntStateOf(0) }
    var dynamic by rememberSaveable { mutableStateOf(false) }
    var info by rememberSaveable { mutableStateOf(false) }
    var selected by rememberSaveable { mutableIntStateOf(-1) }
    var runtime by rememberSaveable { mutableIntStateOf(0) }
    var source by rememberSaveable { mutableStateOf<android.net.Uri?>(null) }
    val dark = when (theme) { 1 -> false; 2 -> true; else -> isSystemInDarkTheme() }
    val context = LocalContext.current
    val palette = if (dynamic && Build.VERSION.SDK_INT >= 31) {
        if (dark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
    } else if (dark) night else day
    val view = LocalView.current
    SideEffect {
        (context as? ComponentActivity)?.let {
            WindowCompat.getInsetsController(it.window, view).apply {
                isAppearanceLightStatusBars = !dark
                isAppearanceLightNavigationBars = !dark
            }
        }
    }
    fun open(id: Int) {
        selected = id
        runtime = 0
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            source = uri
            open(images.size)
        }
    }
    fun navigate(index: Int) { page = index; selected = -1 }
    BackHandler(selected >= 0 || page != 0) {
        if (selected >= 0) selected = -1 else navigate(0)
    }
    MaterialTheme(colorScheme = palette, motionScheme = MotionScheme.expressive()) {
        DockLaunch(installer,page==0 && selected<0 && !info)
        if(Sessions.visible?.let { it.exit!=null }!=false) HomeMoveNotice()
        Sessions.visible?.let { console ->
            key(console) { Workspace(console) }
            return@MaterialTheme
        }
        Sessions.openingHome?.let { label ->
            AlertDialog(onDismissRequest={}, title={Text(label)},text={ LinearProgressIndicator(Modifier.fillMaxWidth()) },
                confirmButton={})
        }
        val notice=Sessions.homeNotices.firstOrNull()
        if(notice!=null) {
            val released=notice.result==HomeRelease.RELEASED
            val otherUses=Sessions.live.values.any { it.exit==null && it.externalHome } ||
                Homes.working.isNotEmpty() || Sessions.opening || installer.status?.running==true
            fun dismiss() { Sessions.homeNotices.remove(notice) }
            AlertDialog(onDismissRequest=::dismiss,
                title={Text(when(notice.result) {
                    HomeRelease.RELEASED -> "Home released"
                    HomeRelease.DISCONNECTED -> "Home disconnected"
                    HomeRelease.UNCONFIRMED -> "Check Home storage"
                    else -> "Reconnect Home"
                })},
                text={Text(notice.item.name+"\n\n"+(notice.result.problem ?:
                    if(otherUses) "This session has finished. Wait for other sessions and transfers using the drive to finish, then eject the drive in Android."
                    else "Luminux has closed this Home. Use Eject in Android and wait for it to finish before unplugging the drive."))},
                confirmButton={
                    if(released) TextButton(::dismiss) { Text("Done") }
                    else TextButton({
                        dismiss()
                        Sessions.open(context,notice.item,notice.task,options=notice.options)
                    },enabled=!Sessions.opening && notice.item.folder !in Homes.working) {
                        Text(if(notice.item.mode==Mode.CHROOT) "Retry chroot" else "Retry")
                    }
                },
                dismissButton={
                    if(!released) TextButton(::dismiss) { Text("Close") }
                })
        } else Sessions.failure?.let { reason ->
            AlertDialog(onDismissRequest={Sessions.failure=null},title={Text(if(reason==HOME_SAVE_FAILED || reason==HOME_INTERRUPTED) "Home kept on device" else "Unable to start")},
                text={Text(reason)},confirmButton={TextButton({Sessions.failure=null}){Text("Close")}})
        }
        BoxWithConstraints(Modifier.fillMaxSize().background(colors.background).safeDrawingPadding()) {
            val wide = maxWidth >= 740.dp
            Row {
                if (wide) NavigationRail(containerColor = Color.Transparent, windowInsets = WindowInsets(0)) {
                    Spacer(Modifier.height(24.dp))
                    Image(painterResource(R.drawable.ic_luminux), "Luminux", Modifier.size(42.dp))
                    Spacer(Modifier.height(36.dp))
                    destinations.forEachIndexed { i, (name, icon) ->
                        NavigationRailItem(page == i, { navigate(i) }, { Icon(icon, null) }, label = { Text(name) })
                        Spacer(Modifier.height(16.dp))
                    }
                }
                Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
                    val editing = selected >= 0
                    val heading = when {
                        editing -> "Desktop setup"
                        page == 0 -> "Luminux"
                        else -> destinations[page].first
                    }
                    Row(Modifier.widthIn(max = 1140.dp).fillMaxWidth().padding(horizontal = 18.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        if (editing) IconButton({ selected = -1 }) {
                            Icon(Icons.Rounded.ArrowBack, "Back")
                        } else if (!wide && page == 0) {
                            Image(painterResource(R.drawable.ic_luminux), null, Modifier.size(36.dp))
                            Spacer(Modifier.width(10.dp))
                        }
                        Text(heading, Modifier.weight(1f), fontSize = if (editing) 24.sp else 30.sp,
                            fontWeight = FontWeight.Bold, letterSpacing = (-1).sp, color = colors.onSurface)
                        TextButton({ info = true }) {
                            Icon(Icons.Rounded.Info, null, Modifier.size(17.dp))
                            Spacer(Modifier.width(5.dp))
                            Text("Alpha")
                        }
                    }
                    Box(Modifier.weight(1f).widthIn(max = 1140.dp).fillMaxWidth()) {
                        key(page, selected) {
                            when {
                                editing -> Setup(selected, runtime, { runtime = it }, source, installer, wide)
                                page == 0 -> Home(wide, installer) { navigate(1) }
                                page == 1 -> Catalog(wide, ::open) { picker.launch(arrayOf("*/*")) }
                                else -> Settings(theme, { theme = it }, dynamic, { dynamic = it }, wide)
                            }
                        }
                    }
                    if (!wide && !editing) NavigationBar(containerColor = colors.surface, windowInsets = WindowInsets(0)) {
                        destinations.forEachIndexed { i, (name, icon) ->
                            NavigationBarItem(page == i, { navigate(i) }, { Icon(icon, null) }, label = { Text(name) })
                        }
                    }
                }
            }
        }
        installer.status?.let { state ->
            fun close() {
                if (state.title == "Base system installed") navigate(0)
                installer.dismiss()
            }
            AlertDialog(
                onDismissRequest = { if (!state.running) close() },
                title = { Text(state.title) },
                text = {
                    Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        Text(state.detail)
                        if (state.running) {
                            if (state.fraction == null) LinearProgressIndicator(Modifier.fillMaxWidth())
                            else LinearProgressIndicator(progress = { state.fraction },modifier = Modifier.fillMaxWidth())
                        }
                    }
                },
                confirmButton = {
                    if (state.running) TextButton(installer::cancel) { Text("Cancel") }
                    else TextButton({ close() }) { Text("Done") }
                }
            )
        }
        if (info) AlertDialog(
            onDismissRequest = { info = false },
            title = { Text("Luminux Alpha") },
            text = { Text("Select a system for its terminal and package tools. All catalog systems offer LXQt. Debian and Ubuntu also offer Xfce and KDE Plasma. Uninstalling Luminux removes its internal systems.") },
            confirmButton = { TextButton({ info = false }) { Text("Got it") } }
        )
    }
}
