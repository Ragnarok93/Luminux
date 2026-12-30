// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Build
import android.os.storage.StorageVolume
import android.provider.DocumentsContract
import java.io.Closeable
import java.util.concurrent.CancellationException
import kotlinx.coroutines.*

internal enum class HomeRelease(val problem:String?=null) {
    NONE,
    RELEASED,
    BUSY("Another process is using Home. Wait for the previous session to finish, then retry."),
    INVALID("This Home couldn’t be verified. Reconnect the original drive. Keep the existing Home file and Luminux app data."),
    MOUNT_FAILED("Luminux verified the Home file, but the private filesystem couldn’t start. Wait for Android to finish mounting the drive and retry chroot. Keep the original Home file and app data."),
    UNAVAILABLE(LIVE_UNAVAILABLE),
    PORTABLE(PORTABLE_UNAVAILABLE),
    DISCONNECTED("Luminux lost access to Home and stopped the session. Reconnect the same drive, wait for Android to mount it, then retry. Unsaved changes may be lost."),
    UNCONFIRMED("Home didn’t confirm a clean shutdown. Keep the drive connected and check it in Android before retrying. Recent changes may be missing.")
}

internal data class HomeNotice(val item:Installed,val task:Task,val options:LaunchOptions?,val result:HomeRelease)

internal fun finalHomeState(live:Boolean,portable:Boolean,lost:Boolean,
                            release:HomeRelease,portablePresent:Boolean):HomeRelease=when {
    lost -> HomeRelease.DISCONNECTED
    live -> if(release==HomeRelease.NONE) HomeRelease.UNCONFIRMED else release
    portable -> if(portablePresent) HomeRelease.RELEASED else HomeRelease.DISCONNECTED
    else -> HomeRelease.NONE
}

internal fun homeOpenFailure(code:Int)=when(code) {
    'B'.code -> HomeRelease.BUSY
    'V'.code -> HomeRelease.INVALID
    'F'.code -> HomeRelease.MOUNT_FAILED
    else -> HomeRelease.UNAVAILABLE
}
internal fun retryLiveOpen(code:Int,create:Boolean)=!create && (code=='B'.code || code=='I'.code)

// A display can be ready several seconds before Android exposes its card.
// Retry discovery only, never a running command or a migration.
internal fun <T> retryHomeOpen(waits:LongArray=longArrayOf(250,500,1000,1500,2000,2500),
                               pause:(Long)->Unit=Thread::sleep,open:()->T):T {
    for(wait in waits) {
        try { return open() }
        catch(e:Exception) {
            if(e is CancellationException || e is InterruptedException || e.message==PORTABLE_UNSAFE ||
                e.message==LIVE_REQUIRES_ROOT || e is SecurityException) throw e
        }
        pause(wait)
    }
    return open()
}

internal fun HomeSelection.driveId():String? {
    if(isPortable(token)) return token.removePrefix("portable:")
    if(!live) return null
    return runCatching {
        val tree=Uri.parse(token)
        if(tree.authority!="com.android.externalstorage.documents") return null
        DocumentsContract.getTreeDocumentId(tree).substringBefore(':',"")
            .takeUnless { it.isBlank() || it=="primary" }
    }.getOrNull()
}

internal fun driveMatches(id:String?,uuid:String?,path:String?):Boolean {
    if(id.isNullOrBlank()) return false
    if(!uuid.isNullOrBlank()) return id.equals(uuid,ignoreCase=true)
    return "/storage/$id".equals(path?.trimEnd('/'),ignoreCase=true)
}

// This listener belongs to the session, not to an Activity or display.
// Storage broadcasts let us close early on Eject. Check the live lease
// too, since a lost reader or an exited FUSE daemon may send no broadcast.
internal class HomeMediaWatch(private val app:Context,private val id:String?,
                              private val available:()->Boolean,private val lost:()->Unit):Closeable {
    private var registered=false
    private var job:Job?=null
    private val receiver=object:BroadcastReceiver() {
        @Suppress("DEPRECATION")
        override fun onReceive(context:Context,intent:Intent) {
            val volume=intent.getParcelableExtra<StorageVolume>(StorageVolume.EXTRA_STORAGE_VOLUME)
            if(driveMatches(id,volume?.uuid,intent.data?.path)) lost()
        }
    }
    fun start() {
        val filter=IntentFilter().apply {
            addAction(Intent.ACTION_MEDIA_EJECT)
            addAction(Intent.ACTION_MEDIA_UNMOUNTED)
            addAction(Intent.ACTION_MEDIA_REMOVED)
            addAction(Intent.ACTION_MEDIA_BAD_REMOVAL)
            addAction(Intent.ACTION_MEDIA_UNMOUNTABLE)
            addDataScheme("file")
        }
        if(id!=null) registered=runCatching {
            if(Build.VERSION.SDK_INT>=33) app.registerReceiver(receiver,filter,Context.RECEIVER_NOT_EXPORTED)
            else app.registerReceiver(receiver,filter)
        }.isSuccess
        job=CoroutineScope(Dispatchers.Main).launch {
            while(isActive) {
                val ok=withContext(Dispatchers.IO) { runCatching { available() }.getOrDefault(false) }
                if(!ok) { lost(); break }
                delay(2000)
            }
        }
    }
    override fun close() {
        job?.cancel()
        if(registered) runCatching { app.unregisterReceiver(receiver) }
        registered=false
    }
}
