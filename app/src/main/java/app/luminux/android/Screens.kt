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
import androidx.compose.ui.*
import androidx.compose.ui.platform.LocalDensity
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
    Distro("Alpine Linux","Xfce",Color(0xFF146885),Icons.Rounded.Landscape)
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
fun Home(wide: Boolean, open: (Int)->Unit, add: ()->Unit) {
    Split(wide, left = {
        Box(Modifier.fillMaxWidth().heightIn(min=if(wide) 330.dp else 264.dp)
            .clip(RoundedCornerShape(32.dp)).clickable(onClickLabel="Review CutefishOS setup") { open(0) }) {
            Landscape(Modifier.matchParentSize())
            Row(Modifier.align(Alignment.BottomStart).fillMaxWidth().padding(22.dp),
                verticalAlignment=Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("CutefishOS",color=Color.White,fontSize=30.sp,lineHeight=36.sp,
                        fontWeight=FontWeight.Bold,letterSpacing=(-.8).sp)
                    Text("PRoot  ·  Internal storage",color=Color(0xFFEAE6FF),fontSize=14.sp)
                }
                Box(Modifier.size(52.dp).background(Color.White,CircleShape),contentAlignment=Alignment.Center) {
                    Icon(Icons.Rounded.Tune,"Desktop setup",tint=Color(0xFF3D297D))
                }
            }
        }
        Button(add, Modifier.fillMaxWidth().heightIn(min=58.dp),shape=RoundedCornerShape(22.dp)) {
            Icon(Icons.Rounded.Add,null)
            Spacer(Modifier.width(8.dp))
            Text("Add desktop",fontSize=17.sp,fontWeight=FontWeight.SemiBold)
        }
    }, right = {
        Section("Other desktops") {
            for (id in 1..2) {
                val d = distros[id]
                Item(d.name,if(id==1) "PRoot  ·  Internal storage" else "chroot  ·  microSD",
                    d.icon,d.color,Modifier.clickable { open(id) }) { Forward() }
            }
        }
        Note("Sample desktops for design review. No Linux systems are installed.")
    })
}

@Composable
private fun Note(text:String) {
    Text(text,Modifier.padding(horizontal=8.dp),style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
}

@Composable
fun Catalog(wide:Boolean, open:(Int)->Unit) {
    Split(wide,left = {
        Section("Linux distributions") {
            distros.forEachIndexed { index,d ->
                Item(d.name,d.label,d.icon,d.color,Modifier.clickable { open(index) }) { Forward() }
            }
        }
    },right = {
        Section("Bring your own") {
            Item("Import root filesystem","ARM64 archive · Unavailable in preview",Icons.Rounded.FolderOpen)
        }
        Note("Choose a sample distribution to explore setup. Image availability and device compatibility are unverified.")
    })
}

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
fun Setup(id:Int, mode:Int, chooseMode:(Int)->Unit, storage:Int, chooseStorage:(Int)->Unit, wide:Boolean) {
    val d = distros[id]
    Split(wide,left = {
        Section("Distribution") { Item(d.name,d.label+"  ·  ARM64",d.icon,d.color) }
        Options("Runtime",listOf(
            Triple("PRoot","No root required",Icons.Rounded.Shield),
            Triple("chroot","Requires root access",Icons.Rounded.Key)
        ),mode,chooseMode)
    }, right = {
        Options("Storage",listOf(
            Triple("Internal storage","On this phone",Icons.Rounded.PhoneAndroid),
            Triple("microSD","Requires compatible media",Icons.Rounded.SdCard)
        ),storage,chooseStorage)
        Surface(shape=curve,color=colors.primaryContainer) {
            Column(Modifier.fillMaxWidth().padding(20.dp), verticalArrangement=Arrangement.spacedBy(6.dp)) {
                Text(d.name + "  ·  " + if(mode==0) "PRoot" else "chroot",fontWeight=FontWeight.Bold,fontSize=19.sp)
                Text(if(storage==0) "Internal storage" else "microSD")
            }
        }
        Note("Preview only. Selections here won’t change your device or request root.")
    })
}

@Composable
fun Settings(theme:Int, setTheme:(Int)->Unit, dynamic:Boolean, setDynamic:(Boolean)->Unit,
             cache:Int, setCache:(Int)->Unit, wide:Boolean) {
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
        Section("Storage cache") {
            Column(Modifier.fillMaxWidth().background(colors.surface).padding(18.dp),
                verticalArrangement=Arrangement.spacedBy(8.dp)) {
                Text("$cache GB",color=colors.primary,style=MaterialTheme.typography.headlineMedium,fontWeight=FontWeight.Bold)
                Text("Internal storage for frequently used files",color=colors.onSurfaceVariant)
                val sizes = listOf(2,4,6,8,10,12,16)
                sizes.chunked(if (LocalDensity.current.fontScale > 1.25f) 2 else 4).forEach { row ->
                    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(6.dp)) {
                        row.forEach { size ->
                            FilterChip(cache == size, { setCache(size) }, label={ Text("$size") },
                                modifier=Modifier.weight(1f))
                        }
                    }
                }
            }
        }
        Note("Preview only. Changing this setting does not allocate storage.")
    })
}
