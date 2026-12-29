// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.channels.Channels
import java.nio.channels.FileChannel
import java.nio.file.*
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.BasicFileAttributes
import java.security.MessageDigest
import java.util.Base64

internal fun requireEmptyHome(path:Path) {
    check(Files.isDirectory(path,NOFOLLOW_LINKS))
    Files.newDirectoryStream(path).use { check(!it.iterator().hasNext()) }
}

// A source is immutable while the instance is stopped. Hash each file as it
// crosses the volume boundary. Only metadata and one I/O buffer live in RAM.
// Read back through a newly opened mount before publishing the new location.
internal fun copyHome(source:Path,destination:Path?,progress:(Long)->Unit):Map<String,String> {
    check(Files.isDirectory(source,NOFOLLOW_LINKS))
    if(destination!=null) requireEmptyHome(destination)
    val manifest=mutableMapOf<String,String>()
    val links=mutableMapOf<Any,Pair<Path,String>>()
    val buffer=ByteArray(256*1024)
    var bytes=0L
    fun name(path:Path)=source.relativize(path).original()
    fun consume(src:Path,attrs:BasicFileAttributes,dst:Path?):String {
        val digest=MessageDigest.getInstance("SHA-256")
        val channel=dst?.let { FileChannel.open(it,StandardOpenOption.CREATE_NEW,StandardOpenOption.WRITE) }
        channel.use {
            val output=it?.let(Channels::newOutputStream)
            Files.newInputStream(src,NOFOLLOW_LINKS).use { input ->
                var count=0L
                while(true) {
                    val n=input.read(buffer)
                    if(n<0) break
                    digest.update(buffer,0,n)
                    output?.write(buffer,0,n)
                    count+=n
                    bytes+=n
                    progress(bytes)
                }
                check(count==attrs.size())
            }
            it?.force(true)
        }
        val after=Files.readAttributes(src,BasicFileAttributes::class.java,NOFOLLOW_LINKS)
        check(attrs.fileKey()==after.fileKey() && attrs.lastModifiedTime()==after.lastModifiedTime())
        return Base64.getEncoder().encodeToString(digest.digest())
    }
    Files.walkFileTree(source,object:SimpleFileVisitor<Path>() {
        override fun preVisitDirectory(dir:Path,attrs:BasicFileAttributes):FileVisitResult {
            if(dir!=source) destination?.let { Files.createDirectory(it.resolve(name(dir))) }
            manifest[name(dir)]="d"+permissions(dir)
            return FileVisitResult.CONTINUE
        }
        override fun postVisitDirectory(dir:Path,failure:java.io.IOException?):FileVisitResult {
            if(failure!=null) throw failure
            destination?.let {
                HomeAttributes(it.resolve(name(dir)),permissions(dir),Files.getLastModifiedTime(dir,NOFOLLOW_LINKS).toMillis()).apply()
            }
            return FileVisitResult.CONTINUE
        }
        override fun visitFile(file:Path,attrs:BasicFileAttributes):FileVisitResult {
            val path=name(file)
            val dst=destination?.resolve(path)
            when {
                attrs.isSymbolicLink -> {
                    val target=Files.readSymbolicLink(file)
                    manifest[path]="s"+target.original()
                    if(dst!=null) Files.createSymbolicLink(dst,target)
                }
                attrs.isRegularFile -> {
                    val original=attrs.fileKey()?.let { links[it] }
                    val linked=if(original!=null && dst!=null) try {
                        Files.createLink(dst,original.first)
                        true
                    } catch(_:java.io.IOException) { false } else false
                    val value=if(linked) checkNotNull(original).second else consume(file,attrs,dst)
                    val mode=permissions(file)
                    if(dst!=null && !linked) {
                        HomeAttributes(dst,mode,attrs.lastModifiedTime().toMillis()).apply()
                        attrs.fileKey()?.let { links[it]=dst to value }
                    }
                    manifest[path]="f$mode/$value"
                }
                else -> check(isHomeSocket(file)) { "Unsupported special file in Home." }
            }
            return FileVisitResult.CONTINUE
        }
    })
    return manifest
}
