// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.Process
import android.os.storage.StorageManager
import android.provider.Settings
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS

// Each installation opts in separately to Android's revocable app-wide grant.
internal const val ANDROID_FILES = "shareAndroidFiles"

private fun allFilesGranted() = Build.VERSION.SDK_INT >= 30 &&
    runCatching { Environment.isExternalStorageManager() }.getOrDefault(false)

internal fun approvedAndroidRoot(profile:DesktopProfile?, selected:Boolean, granted:Boolean,
                                 uid:Int, primary:()->File?):File? {
    if(profile!=DesktopProfile.DEBIAN || !selected || !granted || uid%100000<10000) return null
    // Match the same Android user as the desktop helper. Never accept an
    // alias, a removable volume or a path supplied by the guest.
    return primary()?.takeIf { it.path=="/storage/emulated/${uid/100000}" }
}

// Called by the trusted Cutefish desktop planner on its IO dispatcher.
// Losing access must leave the desktop usable without the share.
internal fun androidFilesRoot(context:Context, item:Installed):File? {
    if(Build.VERSION.SDK_INT<30) return null
    return runCatching {
        val selected=storagePreferences(context,item).getBoolean(ANDROID_FILES,false)
        approvedAndroidRoot(item.catalogProfile,selected,selected && allFilesGranted(),Process.myUid()) {
            val volume=context.getSystemService(StorageManager::class.java)?.primaryStorageVolume
            if(volume?.isEmulated==true && volume.state==Environment.MEDIA_MOUNTED) volume.directory else null
        }?.takeIf { it.canonicalFile==it && Files.isDirectory(it.toPath(),NOFOLLOW_LINKS) &&
            it.canRead() && it.canWrite() }
    }.getOrNull()
}

@Composable
internal fun AndroidFilesSettings(item:Installed, enabled:Boolean) {
    if(Build.VERSION.SDK_INT<30 || item.catalogProfile!=DesktopProfile.DEBIAN) return
    val context=LocalContext.current
    val activity=LocalActivity.current as? MainActivity
    val prefs=remember(item.folder) { storagePreferences(context,item) }
    var selected by remember(prefs) { mutableStateOf(prefs.getBoolean(ANDROID_FILES,false)) }
    val granted=remember(activity?.resumeEpoch) { allFilesGranted() }
    var unavailable by remember { mutableStateOf(false) }
    HorizontalDivider()
    Text("Android files",style=MaterialTheme.typography.titleMedium)
    Text("When you trust this Cutefish desktop, all its apps can read, edit and delete shared files in Internal storage. Android’s All files access permission applies to Luminux as a whole.",
        style=MaterialTheme.typography.bodyMedium)
    SettingSwitch("Share with this desktop",selected,enabled && (granted || selected)) {
        prefs.edit().putBoolean(ANDROID_FILES,it).apply()
        selected=it
    }
    Text(when {
        selected && !granted -> "Sharing paused. Restore All files access for Luminux or turn off sharing."
        !granted -> "Allow All files access for Luminux in Android settings, then turn on sharing here."
        selected -> "End and reopen with Trust this Cutefish desktop enabled. Open Files → Favorites → Android."
        else -> "Sharing is off for this system. End any running desktop to disconnect its files."
    },style=MaterialTheme.typography.bodyMedium,color=colors.onSurfaceVariant)
    OutlinedButton(onClick={
        val app=Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
            Uri.fromParts("package",context.packageName,null))
        unavailable=runCatching { context.startActivity(app) }
            .recoverCatching { context.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION)) }
            .isFailure
    },enabled=enabled,modifier=Modifier.fillMaxWidth().heightIn(min=48.dp)) {
        Text(if(granted) "Review All files access" else "Open All files access")
    }
    if(unavailable) Text("Open Android Settings → Special app access → All files access and choose Luminux.",
        color=colors.error)
}
