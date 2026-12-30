// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.URL
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import javax.net.ssl.HttpsURLConnection
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

// Only this release, requested in the visible catalog desktop and approved
// on Android. The guest supplies no URL, filename, version or checksum.
private const val DARLING_BASE="https://objectstorage.eu-frankfurt-1.oraclecloud.com/n/frkl6trjljgg/b/darlinghq/o/nightly/20261229/darling-20261229-cca9d807b4-"
internal val darlingArchives=listOf(
    ImageSpec("host-arm64.tar.xz","cca9d807b4",DARLING_BASE+"host-arm64.tar.xz",
        "ac5e64ade28609e6497cae10169c0741d85f5234c27809b71970b0d04f5c39de",6167404L,0),
    ImageSpec("macho.tar.xz","cca9d807b4",DARLING_BASE+"macho.tar.xz",
        "4ef13a7d0c610100b8236fbc8121c32bbc692256d097f4dc7d6b335d5dce37b5",349180696L,0)
)

private class ExpiredBuild:IOException()
private class TransferCancelled:CancellationException()

private fun downloadDarling(image:ImageSpec,receive:(InputStream)->Unit) {
    val con=URL(image.url).openConnection() as HttpsURLConnection
    try {
        con.connectTimeout=15000
        con.readTimeout=20000
        con.instanceFollowRedirects=false
        con.setRequestProperty("Accept-Encoding","identity")
        when(con.responseCode) {
            200 -> con.inputStream.use(receive)
            404,410 -> throw ExpiredBuild()
            else -> throw IOException()
        }
    } finally { con.disconnect() }
}

// Stage both archives outside the guest. Publish as one directory into this
// session's private /tmp, never follow a guest path into a different Home.
internal fun stageDarlingArchives(parent:File,session:File,cache:StorageCache,
    archives:List<ImageSpec>,fetch:(ImageSpec,(InputStream)->Unit)->Unit,
    checkpoint:()->Unit,emit:(String)->Unit) {
    require(Files.isDirectory(session.toPath(),NOFOLLOW_LINKS))
    val dest=File(session,"luminux-darling").toPath()
    check(!Files.exists(dest,NOFOLLOW_LINKS))
    val dir=Files.createTempDirectory(parent.toPath(),"darling-").toFile()
    try {
        val total=archives.sumOf { it.bytes }
        var done=0L
        var last=-1
        for(spec in archives) {
            checkpoint()
            val key="darling:"+spec.sha
            val target=File(dir,spec.name)
            fun progress(n:Long) {
                checkpoint()
                val pct=((done+n)*100/total).toInt()
                if(pct>last) { last=pct; emit("download$pct") }
            }
            if(!cache.restore(key,target,spec.bytes,spec.sha,progress=::progress)) {
                fetch(spec) { input -> stageArchive(input,target,spec,::progress) }
                cache.store(key,target,spec.bytes,spec.sha) { checkpoint() }
            }
            check(target.length()==spec.bytes && target.setReadOnly())
            done+=spec.bytes
        }
        checkpoint()
        Files.move(dir.toPath(),dest,ATOMIC_MOVE)
    } finally { removeTree(dir) }
}

internal suspend fun prepareDarling(app:Context,item:Installed,session:File,emit:(String)->Unit):Int {
    require(item.catalogProfile==DesktopProfile.DEBIAN)
    val parent=app.cacheDir
    val stop=File(session,"luminux-darling.cancel").toPath()
    val context=currentCoroutineContext()
    // A shared, disposable cache holds verified public downloads only. Each
    // desktop unpacks a separate copy and manages its own writable prefix.
    val cache=StorageCache(app)
    if(parent.usableSpace<1024*MIB) return 102
    return try {
        stageDarlingArchives(parent,session,cache,darlingArchives,::downloadDarling,{
            context.ensureActive()
            if(Files.exists(stop,NOFOLLOW_LINKS)) throw TransferCancelled()
        },emit)
        0
    } catch(_:TransferCancelled) { 104 }
      catch(_:ExpiredBuild) { 105 }
      catch(_:IOException) { if(parent.usableSpace<512*MIB) 102 else 101 }
}
