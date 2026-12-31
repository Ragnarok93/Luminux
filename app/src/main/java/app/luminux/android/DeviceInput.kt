// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.os.Build
import android.os.UserManager
import android.provider.Settings
import android.view.inputmethod.InputMethodManager
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.*

@Composable
internal fun KeyboardOptionsPanel(activity:MainActivity) {
    var failed by remember { mutableStateOf(false) }
    Text("Choose an enabled keyboard for Android text input. Change the Linux keyboard layout and key repeat in Cutefish.")
    Button({
        failed=runCatching {
            checkNotNull(activity.getSystemService(InputMethodManager::class.java)).showInputMethodPicker()
        }.isFailure
    },enabled=activity.resumed) { Text("Choose keyboard") }
    if(failed) Text("The keyboard picker is unavailable. Try Android input settings.")
}

// Only Android UI can select the setting and value. Never interpolate a marker,
// device name, or other guest string into the command. Vendor devices may
// expose the lapdock's touchpad as a mouse or ignore AOSP touchpad preferences.
internal enum class PointerSetting(val title:String,val key:String,val range:IntRange,val minimum:Int) {
    MOUSE("Mouse speed","pointer_speed",-7..7,26),
    PAD("Touchpad speed","touchpad_pointer_speed",-7..7,34),
    NATURAL("Natural scrolling","touchpad_natural_scrolling",0..1,34),
    TAP("Tap to click","touchpad_tap_to_click",0..1,34);

    fun label(value:Int)=if(range.first!=0) value.toString() else if(value==1) "On" else "Off"

    fun current(context:Context)=runCatching {
        Settings.System.getInt(context.contentResolver,key).takeIf { it in range }
    }.getOrNull()

    fun command(value:Int,chroot:Boolean,systemUser:Boolean,sdk:Int):String? {
        if(!chroot || !systemUser || sdk<minimum || value !in range) return null
        val settings="/system/bin/settings --user 0"
        return "$settings put system $key $value && " +
            "[ \"\$(${settings} get system $key)\" = \"$value\" ]"
    }
}

@Composable
internal fun PointerControls(activity:MainActivity,console:Console) {
    val scope=rememberCoroutineScope()
    val owner=remember(activity) {
        runCatching { activity.getSystemService(UserManager::class.java)?.isSystemUser==true }.getOrDefault(false)
    }
    var pending by remember { mutableStateOf<Pair<PointerSetting,Int>?>(null) }
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf("") }
    var revision by remember { mutableIntStateOf(0) }
    val canWrite=owner && console.hostChroot()
    LaunchedEffect(activity.resumed) { if(!activity.resumed) pending=null }
    Text("A lapdock touchpad may work as a mouse. Some devices ignore Android’s touchpad preferences.")
    if(message.isNotEmpty()) Text(message)
    val choice=pending
    if(busy) {
        LinearProgressIndicator(Modifier.fillMaxWidth())
        return
    }
    if(choice!=null) {
        val (setting,value)=choice
        Text("Set ${setting.title} to ${setting.label(value)} for Android and Linux? This uses root once and persists after the session ends.")
        Button({
            pending=null
            if(!activity.resumed || !canUseControls(console,activity)) return@Button
            busy=true
            val root=console.hostChroot()
            scope.launch {
                try {
                    val applied=withContext(Dispatchers.IO) {
                        HostRadios.setPointer(setting,value,root,owner)
                    }
                    message=if(applied) "Saved ${setting.title} · ${setting.label(value)}"
                        else "Android did not confirm this preference."
                    revision++
                } catch(e:CancellationException) { throw e }
                catch(_:Exception) { message="This device did not allow the change." }
                finally { busy=false }
            }
        },enabled=activity.resumed && canWrite) { Text("Apply with root") }
        OutlinedButton({ pending=null }) { Text("Cancel") }
        return
    }
    if(!canWrite) Text("Changing phone pointer settings requires chroot in Android’s primary user. Desktop controls are available below.")
    for(setting in PointerSetting.entries.filter { Build.VERSION.SDK_INT>=it.minimum }) {
        val current=remember(activity.resumeEpoch,revision,setting) { setting.current(activity) }
        Text(setting.title+" · "+(current?.let { setting.label(it) } ?: "Not reported"))
        if(!canWrite) continue
        if(setting.range.first<0) {
            var speed by remember(activity.resumeEpoch,revision,setting) { mutableIntStateOf(current ?: 0) }
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                OutlinedButton({speed--},enabled=speed>setting.range.first){Text("−")}
                Button({pending=setting to speed}) {Text("Set to $speed")}
                OutlinedButton({speed++},enabled=speed<setting.range.last){Text("+")}
            }
        } else Row(horizontalArrangement=Arrangement.spacedBy(8.dp)) {
            for(value in setting.range) OutlinedButton({pending=setting to value}) {Text(setting.label(value))}
        }
    }
    console.desktop?.let { DesktopControlsPanel(it) }
}
