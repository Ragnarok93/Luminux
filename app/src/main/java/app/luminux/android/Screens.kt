package app.luminux.android

import android.os.Build
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.*
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private data class Distro(val name: String, val label: String, val color: Color, val icon: ImageVector)
private val distros = listOf(
    Distro("CutefishOS","Cutefish Desktop",Color(0xFF6751CA),Icons.Rounded.Waves),
    Distro("Ubuntu","GNOME",Color(0xFFC84B19),Icons.Rounded.Hub),
    Distro("Debian","Xfce",Color(0xFFC62459),Icons.Rounded.Adjust),
    Distro("Fedora","GNOME",Color(0xFF295EAB),Icons.Rounded.Layers),
    Distro("Arch Linux","KDE Plasma",Color(0xFF067AB5),Icons.Rounded.ChangeHistory),
    Distro("Alpine Linux","LXQt",Color(0xFF146885),Icons.Rounded.Landscape)
)
private val curve = RoundedCornerShape(26.dp)

@Composable
private fun Split(wide: Boolean, left: @Composable ColumnScope.() -> Unit, right: @Composable ColumnScope.() -> Unit) {
    val scroll = rememberScrollState()
    val gap = Arrangement.spacedBy(16.dp)
    val modifier = Modifier.fillMaxSize().verticalScroll(scroll).padding(start=18.dp,end=18.dp,top=4.dp,bottom=28.dp)
    if (wide) Row(modifier, horizontalArrangement = Arrangement.spacedBy(22.dp)) {
        Column(Modifier.weight(1f), verticalArrangement = gap, content = left)
        Column(Modifier.weight(1f), verticalArrangement = gap, content = right)
    } else Column(modifier, verticalArrangement = gap) {
        left()
        right()
    }
}

@Composable
private fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(title, Modifier.padding(start=6.dp), fontSize=19.sp,
            fontWeight=FontWeight.SemiBold, color=colors.onSurface)
        Column(Modifier.fillMaxWidth().clip(curve),verticalArrangement = Arrangement.spacedBy(3.dp), content=content)
    }
}

@Composable
private fun Item(
    title: String, detail: String, icon: ImageVector, tint: Color = colors.primary,
    modifier: Modifier = Modifier, end: @Composable () -> Unit = {}
) {
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(6.dp)).background(colors.surface)
        .then(modifier).padding(horizontal=16.dp,vertical=15.dp),
        verticalAlignment=Alignment.CenterVertically, horizontalArrangement=Arrangement.spacedBy(13.dp)) {
        Box(Modifier.size(46.dp).background(tint.copy(alpha=.13f),RoundedCornerShape(16.dp)),
            contentAlignment=Alignment.Center) {
            Icon(icon, null, tint=if (colors.surface == Color.White) tint else colors.primary)
        }
        Column(Modifier.weight(1f)) {
            Text(title,fontWeight=FontWeight.SemiBold,color=colors.onSurface,fontSize=17.sp)
            Text(detail,color=colors.onSurfaceVariant,style=MaterialTheme.typography.bodyMedium)
        }
        end()
    }
}

@Composable
private fun Forward() = Icon(Icons.Rounded.ChevronRight, null,tint=colors.onSurfaceVariant)

@Composable
fun Home(wide: Boolean, installer: Installer, add: ()->Unit) {
    var focusId by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf<String?>(null) }
    val focused:Installed? = installer.installed.find { it.folder.name==focusId }
    focused?.let { item ->
        SystemSheet(item, {focusId=null}, {focusId=null; installer.checkAgain(item)})
        return
    }
    val all = installer.installed
    val first = all.firstOrNull()
    Split(wide, left = {
        all.forEach { item ->
            val move=Homes.working[item.folder]
            if(move!=null) Section("Moving Home") {
                Box(Modifier.padding(16.dp)) { HomeMoveProgress(item,move) }
            }
        }
        Box(Modifier.fillMaxWidth().heightIn(min=if(wide) 330.dp else 264.dp)
            .clip(RoundedCornerShape(32.dp)).clickable { if (first == null) add() else focusId = first.folder.name }) {
            Landscape(Modifier.matchParentSize())
            Row(Modifier.align(Alignment.BottomStart).fillMaxWidth().padding(22.dp),
                verticalAlignment=Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(first?.name ?: "Your first system",color=Color.White,fontSize=28.sp,lineHeight=34.sp,
                        fontWeight=FontWeight.Bold,letterSpacing=(-.8).sp)
                    Text(first?.let { it.mode.label+"  ·  Internal Linux system" } ?: "Choose a Linux distribution",
                        color=Color(0xFFEAE6FF),fontSize=14.sp)
                }
                Box(Modifier.size(52.dp).background(Color.White,CircleShape),contentAlignment=Alignment.Center) {
                    Icon(if (first == null) Icons.Rounded.ArrowForward else Icons.Rounded.Tune,null,tint=Color(0xFF3D297D))
                }
            }
        }
        Button(add, Modifier.fillMaxWidth().heightIn(min=58.dp),shape=RoundedCornerShape(22.dp)) {
            Icon(Icons.Rounded.Add,null)
            Spacer(Modifier.width(8.dp))
            Text("Add desktop",fontSize=17.sp,fontWeight=FontWeight.SemiBold)
        }
    }, right = {
        if (all.size>1) Section("Other systems") {
            all.drop(1).forEach { item ->
                Item(item.name,item.mode.label+"  ·  "+item.folder.name.takeLast(6),
                    Icons.Rounded.Computer,modifier=Modifier.clickable { focusId = item.folder.name }) { Forward() }
            }
        }
        if (first == null) Section("Choose a runtime") {
            Item("PRoot","Runs without Android root access",Icons.Rounded.Shield)
            Item("chroot","Uses your existing root manager",Icons.Rounded.Key)
        }
        if(Sessions.opening) LinearProgressIndicator(Modifier.fillMaxWidth())
        val consoles=Sessions.live.values.filter { it.item.folder !in Homes.working }
        if(consoles.isNotEmpty()) Section("Sessions") {
            consoles.forEach { console ->
                EndSessionDialog(console)
                val status=when {
                    console.ending -> "Ending session…"
                    console.exit!=null -> "Exit ${console.exit}"
                    else -> "Resume"
                }
                Item(console.item.name,console.title+" · "+status,
                    Icons.Rounded.Terminal,modifier=Modifier.clickable(enabled=!console.ending) { Sessions.visible=console }) {
                    if(console.exit!=null) Forward()
                    else if(!console.ending) IconButton({console.confirmEnd=true}) {
                        Icon(Icons.Rounded.PowerSettingsNew,"End session for ${console.item.name}",tint=colors.error)
                    }
                }
            }
        }
        Note(if(first==null) "Install a system, then choose a desktop." else "Select a system to manage its desktop, terminal or packages.")
    })
}

@Composable
fun Catalog(wide:Boolean, open:(Int)->Unit, pick:()->Unit) {
    Split(wide,left = {
        Section("ARM64 base systems") {
            images.forEachIndexed { index,spec ->
                val d=distros.first { it.name==spec.name }
                val desktops=spec.profile?.environments.orEmpty().joinToString(" / ") { it.label }
                Item(d.name,spec.release+"  ·  "+formatSize(spec.bytes)+"  ·  "+desktops,d.icon,d.color,Modifier.clickable { open(index) }) { Forward() }
            }
        }
        Section("Bring your own") {
            Item("Import root filesystem","ARM64 .tar or .tar.gz",Icons.Rounded.FolderOpen,
                modifier=Modifier.clickable(onClick=pick)) { Forward() }
        }
    },right = {
        Section("Desktop previews") {
            val fish=distros.first { it.name==cutefishBase.name }
            val supported=android.os.Build.VERSION.SDK_INT>=30
            Item(fish.name,if(supported) "Debian 13 · Cutefish nightly apps on Wayland" else "Requires Android 11 or later",
                fish.icon,fish.color,Modifier.clickable(enabled=supported) { open(cutefishPresetId) }) { if(supported) Forward() }
        }
        Section("Not yet available") {
            distros.filter { d -> d.name!=cutefishBase.name && images.none { it.name==d.name } }.forEach { d ->
                Item(d.name,"No verified image",d.icon,d.color)
            }
        }
    })
}

private fun formatSize(n:Long)="%.1f MiB".format(n.toDouble()/MIB)

@Composable
private fun Options(title:String, choices:List<Triple<String,String,ImageVector>>, selected:Int, change:(Int)->Unit) {
    Section(title) {
        Column(Modifier.selectableGroup(),verticalArrangement=Arrangement.spacedBy(3.dp)) {
            choices.forEachIndexed { index,(label,desc,icon) ->
                Item(label,desc,icon,modifier=Modifier.selectable(selected == index,role=Role.RadioButton,
                    onClick={ change(index) })) { RadioButton(selected == index, onClick=null) }
            }
        }
    }
}

@Composable
fun Setup(id:Int, mode:Int, chooseMode:(Int)->Unit, uri:android.net.Uri?, installer:Installer, wide:Boolean) {
    val known=if(id==cutefishPresetId) cutefishBase else images.getOrNull(id)
    val selected=Mode.entries[mode]
    val context=LocalContext.current
    var cacheGB by rememberSaveable(id) { mutableIntStateOf(defaultCacheLimit(context)) }
    var bulk by rememberSaveable(id,mode) { mutableStateOf("") }
    var choosingBulk by remember(id) { mutableStateOf(false) }
    var driver by androidx.compose.runtime.saveable.rememberSaveable(id) { mutableStateOf(CANVAS) }
    var sha by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf("") }
    var trusted by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    val spec=known ?: ImageSpec("Imported Linux","","",sha.trim(),0,0)
    val valid=spec.sha.isEmpty() || spec.sha.matches(Regex("[0-9a-fA-F]{64}"))
    Split(wide,left = {
        Section("Distribution") {
            Item(spec.name,if (known==null) "Local archive  ·  ARM64" else spec.release+"  ·  ARM64",
                distros.find { it.name==spec.name }?.icon ?: Icons.Rounded.FolderOpen)
        }
        if(known==cutefishBase) Note("This installs a separate Debian 13 base. Then choose Install Cutefish preview for signed nightly apps. Setup includes Reef for Mac apps and Windows Apps by default. You can turn either off before downloading.")
        Options("Runtime",listOf(
            Triple("PRoot","No root required",Icons.Rounded.Shield),
            Triple("chroot","Requires root access",Icons.Rounded.Key)
        ),mode,chooseMode)
        DriverPicker(driver,known!=null){driver=it}
        if (known==null) {
            OutlinedTextField(value=sha,onValueChange={sha=it},singleLine=true,modifier=Modifier.fillMaxWidth(),
                label={ Text("SHA-256 (optional)") },isError=!valid)
            Note("Only use trusted files. Root filesystems can run code as this app. The runtime is not a security sandbox.")
            Row(verticalAlignment=Alignment.CenterVertically) {
                Checkbox(trusted,{ trusted=it })
                Text("I trust this archive",color=colors.onSurface)
            }
        }
    }, right = {
        Section("Storage") {
            Item("Linux system · Internal",if(known==null) "Up to 512 MiB archive · 2 GiB expanded" else
                formatSize(spec.bytes)+" download · about "+formatSize(spec.installed)+" installed", Icons.Rounded.PhoneAndroid)
            Column(Modifier.fillMaxWidth().background(colors.surface).padding(16.dp),
                verticalArrangement=Arrangement.spacedBy(8.dp)) {
                BulkPicker(bulk,choosingBulk,{ choosingBulk=it },selected) { bulk=it }
            }
            Column(Modifier.fillMaxWidth().background(colors.surface).padding(16.dp),
                verticalArrangement=Arrangement.spacedBy(6.dp)) {
                Text("Persistent cache · $cacheGB GB",style=MaterialTheme.typography.titleMedium)
                Text("Verified downloads stay on internal storage for this system. Space is used as needed.",
                    style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
                CacheSizes(cacheGB) { cacheGB=it }
            }
        }
        if (known!=null) Note(java.net.URL(known.url).host+" · SHA-256 checked before extraction")
        Note("Desktop packages install separately. Keep Luminux open during installation. Each installation uses separate storage.")
        Button({confirm=true},Modifier.fillMaxWidth().heightIn(min=56.dp),
            enabled=!choosingBulk && (known!=null || (uri!=null && trusted && valid))) { Text("Install with "+selected.label) }
    })
    if (confirm) AlertDialog(onDismissRequest={confirm=false},
        title={Text("Install "+spec.name+"?")},
        text={ Text(selected.label+"  ·  Internal Linux system\n"+
             "Home · "+bulkLabel(bulk)+"\nCache · $cacheGB GB\n\n"+
            (if(selected==Mode.CHROOT) "Luminux will request root to enter the filesystem. " else "No Android root needed. ")+
            (if(known==null && spec.sha.isBlank()) "This archive is unverified. " else "")+
            (if(isPortable(bulk)) "Uninstalling Luminux can erase app-specific removable folders. " else if(bulk.isNotEmpty()) "Clearing Luminux data or uninstalling it permanently removes the Home key. " else "")+
            "A shell check runs before the system is saved.",Modifier.verticalScroll(rememberScrollState())) },
        confirmButton={TextButton({confirm=false;installer.install(spec,selected,if(known==null) uri else null,driver,cacheGB,bulk)},enabled=!choosingBulk){Text("Install")}},
        dismissButton={TextButton({confirm=false}){Text("Cancel")}})
}

@Composable
fun Settings(theme:Int, setTheme:(Int)->Unit, dynamic:Boolean, setDynamic:(Boolean)->Unit, wide:Boolean) {
    Split(wide,left = {
        Options("Appearance",listOf(
            Triple("System","Follow device theme",Icons.Rounded.BrightnessAuto),
            Triple("Light","Light surfaces",Icons.Rounded.LightMode),
            Triple("Dark","Dark surfaces",Icons.Rounded.DarkMode)
        ),theme,setTheme)
        if(Build.VERSION.SDK_INT >= 31) {
            Column(Modifier.clip(curve)) {
                Item("Dynamic color","Use wallpaper colors",Icons.Rounded.Palette,
                    modifier=Modifier.clickable { setDynamic(!dynamic) }) { Switch(dynamic, onCheckedChange=null) }
            }
        }
    }, right = {
        Section("Storage cache") { CacheSettings() }
    })
}

@Composable
private fun Note(text: String) {
    Text(text, Modifier.padding(horizontal=8.dp),style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
}
