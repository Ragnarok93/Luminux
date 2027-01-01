package app.luminux.android

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import java.io.File
import java.net.InetAddress
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING

// The exact file in the pinned Debian 13 slim archive. A matching IP alone
// does not identify the stock file. Never adopt a user's custom resolver.
internal const val DEBIAN_STOCK_DNS = "# https://1.1.1.1 (privacy-focused, highly-available DNS service)\n" +
    "nameserver 1.1.1.1\nnameserver 1.0.0.1\n"
private const val MARKER="# Managed by Luminux\n"

internal fun guestServers(addresses:List<InetAddress>)=addresses.asSequence()
    .filterNot { it.isAnyLocalAddress || it.isMulticastAddress || it.isLinkLocalAddress }
    .mapNotNull { it.hostAddress?.substringBefore('%') }.distinct().take(3).toList()

// Read and replace files only on the worker thread.
internal fun updateResolver(root:File,servers:List<String>,stockDebian:Boolean=false) {
    if(servers.isEmpty()) return
    val etc=File(root,"etc").toPath()
    require(Files.isDirectory(root.toPath(),NOFOLLOW_LINKS) && Files.isDirectory(etc,NOFOLLOW_LINKS))
    val dest=etc.resolve("resolv.conf")
    val next=MARKER+servers.take(3).joinToString("") { "nameserver $it\n" }
    if(Files.exists(dest,NOFOLLOW_LINKS)) {
        if(!Files.isRegularFile(dest,NOFOLLOW_LINKS) || Files.size(dest)>4096) return
        val old=Files.newInputStream(dest,NOFOLLOW_LINKS).use { input ->
            val data=ByteArray(4097)
            var count=0
            while(count<data.size) {
                val n=input.read(data,count,data.size-count)
                if(n<0) break
                count+=n
            }
            if(count==data.size) return
            String(data,0,count,Charsets.UTF_8)
        }
        if(old==next) return
        if(old.isNotBlank() && !old.startsWith(MARKER) && !(stockDebian && old==DEBIAN_STOCK_DNS)) return
    }
    val tmp=Files.createTempFile(etc,".dns","")
    try {
        Files.newOutputStream(tmp,NOFOLLOW_LINKS).use { it.write(next.toByteArray()) }
        Files.move(tmp,dest,ATOMIC_MOVE,REPLACE_EXISTING)
    } finally { Files.deleteIfExists(tmp) }
}

// Sample and publish under one lock so a concurrent Store operation cannot
// write an old Wi-Fi snapshot after the desktop handled a network switch.
@Synchronized
internal fun refreshGuestDns(context:Context,item:Installed) {
    val manager=context.getSystemService(ConnectivityManager::class.java)
    val network=manager.activeNetwork ?: return
    val servers=manager.getLinkProperties(network)?.dnsServers ?: return
    if(manager.activeNetwork!=network) return
    updateResolver(File(item.folder,"rootfs"),guestServers(servers),
        stockDebian=item.mode==Mode.CHROOT && item.catalogProfile==DesktopProfile.DEBIAN)
}

// A default route change need not restart the desktop. Always resample the
// current network on the worker, even when a superseded callback was queued.
internal fun watchGuestDns(app:Context,item:Installed):Job=CoroutineScope(Dispatchers.IO).launch {
    val manager=app.getSystemService(ConnectivityManager::class.java)
    val changes=Channel<Unit>(Channel.CONFLATED)
    val listener=object:ConnectivityManager.NetworkCallback() {
        override fun onLinkPropertiesChanged(network:Network,linkProperties:LinkProperties) {
            changes.trySend(Unit)
        }
    }
    // Android may refuse a callback when its per-UID quota is exhausted.
    // The initial resolver and normal refresh at each package job still work.
    try { manager.registerDefaultNetworkCallback(listener) } catch(_:RuntimeException) { return@launch }
    try {
        for(event in changes) runCatching { refreshGuestDns(app,item) }
    } finally {
        changes.close()
        runCatching { manager.unregisterNetworkCallback(listener) }
    }
}
