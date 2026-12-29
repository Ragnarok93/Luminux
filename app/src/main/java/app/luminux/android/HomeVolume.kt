// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import com.google.crypto.tink.subtle.AesGcmHkdfStreaming
import java.io.*
import java.nio.channels.Channels
import java.nio.channels.FileChannel
import java.nio.file.*
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.attribute.*
import java.security.DigestOutputStream
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.UUID
import kotlin.math.min

// Reader and compatibility writer for the segmented 0.7.106 Home format.
// A rooted upgrade can decode straight into a fresh live volume.
internal interface HomeDisk {
    fun create(name:String):OutputStream
    fun read(name:String):InputStream
    fun remove(name:String)
}

internal data class HomeImage(val id:String,val parts:Int,val bytes:Long,val key:ByteArray) {
    init {
        require(UUID.fromString(id).toString()==id && parts in 1..65536 && bytes>=0 && key.size==32)
    }
    fun part(index:Int)="home-$id-$index.lxh"
    fun discard(disk:HomeDisk) {
        for(i in 0 until parts) runCatching { disk.remove(part(i)) }
    }
    fun stream()=AesGcmHkdfStreaming(key,"HmacSha256",32,1024*1024,0)
}

private class HomeWriter(val disk:HomeDisk, val image:HomeImage, val limit:Int):OutputStream() {
    var count=0
    private var remaining=0
    private var current:OutputStream?=null
    override fun write(b:Int)=write(byteArrayOf(b.toByte()),0,1)
    override fun write(b:ByteArray,off:Int,len:Int) {
        var offset=off
        while(offset<off+len) {
            if(remaining==0) {
                close()
                check(count<65536)
                current=disk.create(image.part(count))
                count++
                remaining=limit
            }
            val n=min(remaining,off+len-offset)
            current!!.write(b,offset,n)
            offset+=n
            remaining-=n
        }
    }
    override fun close() {
        val stream=current
        current=null
        stream?.close()
    }
}

private class HomeReader(val disk:HomeDisk,val image:HomeImage):InputStream() {
    private var current:InputStream?=null
    private var index=0
    override fun read():Int {
        val one=ByteArray(1)
        return if(read(one,0,1)<0) -1 else one[0].toInt() and 255
    }
    override fun read(b:ByteArray,off:Int,len:Int):Int {
        if(len==0) return 0
        while(true) {
            if(current==null) {
                if(index==image.parts) return -1
                current=disk.read(image.part(index++))
            }
            val n=current!!.read(b,off,len)
            if(n>=0) return n
            close()
        }
    }
    override fun close() {
        val stream=current
        current=null
        stream?.close()
    }
}

private const val HOME_MAGIC=0x4c584801
private const val DIRECTORY=1
private const val REGULAR=2
private const val LINK=3
private const val HARD=4

private val androidRuntime=System.getProperty("java.vm.name")=="Dalvik"

internal fun permissions(path:Path):Int {
    if(androidRuntime) return android.system.Os.lstat(path.toString()).st_mode and 0x1ff
    val flags=Files.getPosixFilePermissions(path,NOFOLLOW_LINKS)
    return flags.fold(0) { mode,bit -> mode or (1 shl (8-bit.ordinal)) }
}

internal fun Path.original():String {
    val text=toString()
    require(fileSystem.getPath(text)==this) { "A filename cannot be represented safely." }
    return text
}

// A single authenticated stream can span FAT32 file boundaries. The older
// generation stays untouched until the app has re-read every byte and committed.
internal fun saveHome(home:Path,disk:HomeDisk,partSize:Int=256*1024*1024,
                      progress:(Long)->Unit={}):HomeImage {
    require(partSize>0 && Files.isDirectory(home,NOFOLLOW_LINKS))
    val image=HomeImage(UUID.randomUUID().toString(),1,0,ByteArray(32).also { SecureRandom().nextBytes(it) })
    val writer=HomeWriter(disk,image,partSize)
    val hash=MessageDigest.getInstance("SHA-256")
    val buffer=ByteArray(256*1024)
    val hardlinks=HashMap<Any,String>()
    var total=0L
    var verified=false
    try {
        writer.use {
            val encrypted=image.stream().newEncryptingStream(DigestOutputStream(writer,hash),image.id.toByteArray())
            DataOutputStream(BufferedOutputStream(encrypted,65536)).use { out ->
                out.writeInt(HOME_MAGIC)
                Files.walkFileTree(home,object:SimpleFileVisitor<Path>() {
                    fun entry(path:Path,attrs:BasicFileAttributes,kind:Int) {
                        out.writeByte(kind)
                        out.writeUTF(home.relativize(path).original())
                        out.writeInt(if(kind==LINK) 0 else permissions(path))
                        out.writeLong(attrs.lastModifiedTime().toMillis())
                    }
                    override fun preVisitDirectory(dir:Path,attrs:BasicFileAttributes):FileVisitResult {
                        entry(dir,attrs,DIRECTORY)
                        return FileVisitResult.CONTINUE
                    }
                    override fun visitFile(file:Path,attrs:BasicFileAttributes):FileVisitResult {
                        when {
                            attrs.isSymbolicLink -> {
                                entry(file,attrs,LINK)
                                out.writeUTF(Files.readSymbolicLink(file).original())
                            }
                            attrs.isRegularFile -> {
                                val first=attrs.fileKey()?.let { hardlinks.putIfAbsent(it,home.relativize(file).original()) }
                                if(first!=null) {
                                    entry(file,attrs,HARD)
                                    out.writeUTF(first)
                                    return FileVisitResult.CONTINUE
                                }
                                entry(file,attrs,REGULAR)
                                out.writeLong(attrs.size())
                                Files.newInputStream(file,NOFOLLOW_LINKS).use { input ->
                                    var left=attrs.size()
                                    while(left>0) {
                                        val n=input.read(buffer,0,min(left,buffer.size.toLong()).toInt())
                                        check(n>0)
                                        out.write(buffer,0,n)
                                        total+=n
                                        left-=n
                                        progress(total)
                                    }
                                    check(input.read()==-1)
                                }
                                val after=Files.readAttributes(file,BasicFileAttributes::class.java,NOFOLLOW_LINKS)
                                check(after.fileKey()==attrs.fileKey() && after.lastModifiedTime()==attrs.lastModifiedTime())
                            }
                            // Only stale Unix sockets are disposable after guest shutdown.
                            else -> check(isHomeSocket(file)) { "Unsupported special file in Home." }
                        }
                        return FileVisitResult.CONTINUE
                    }
                })
                out.writeByte(0)
            }
        }
        val saved=image.copy(parts=writer.count,bytes=total)
        val actual=MessageDigest.getInstance("SHA-256")
        HomeReader(disk,saved).use { input ->
            var read=0L
            while(true) {
                val n=input.read(buffer)
                if(n<0) break
                actual.update(buffer,0,n)
                read+=n
                progress(total+read)
            }
        }
        check(hash.digest().contentEquals(actual.digest())) { "Home verification failed." }
        verified=true
        return saved
    } finally {
        if(!verified) for(i in 0 until writer.count) runCatching { disk.remove(image.part(i)) }
    }
}

internal data class HomeAttributes(val path:Path,val mode:Int,val time:Long) {
    fun apply() {
        Files.setLastModifiedTime(path,FileTime.fromMillis(time))
        if(androidRuntime) android.system.Os.chmod(path.toString(),mode)
        else Files.setPosixFilePermissions(path,PosixFilePermission.values().filterTo(mutableSetOf()) {
            mode and (1 shl (8-it.ordinal))!=0
        })
    }
}

// Only for detached or incomplete trees outside the guest. Package and
// language caches often use read-only directories. Do not follow their links.
internal fun discardPrivateHome(path:Path) {
    if(!Files.exists(path,NOFOLLOW_LINKS)) return
    Files.walkFileTree(path,object:SimpleFileVisitor<Path>() {
        override fun preVisitDirectory(dir:Path,attrs:BasicFileAttributes):FileVisitResult {
            check(dir.toFile().setWritable(true,true))
            return FileVisitResult.CONTINUE
        }
        override fun visitFile(file:Path,attrs:BasicFileAttributes):FileVisitResult {
            Files.delete(file)
            return FileVisitResult.CONTINUE
        }
        override fun postVisitDirectory(dir:Path,failure:IOException?):FileVisitResult {
            if(failure!=null) throw failure
            Files.delete(dir)
            return FileVisitResult.CONTINUE
        }
    })
}

// Extract only inside a fresh private directory. Links are created last, so
// even absolute guest links such as Wine's Z: -> / are never traversed.
internal fun loadHome(home:Path,disk:HomeDisk,image:HomeImage,progress:(Long)->Unit={},
                      staging:Path=home.parent,intoLive:Boolean=false) {
    if(intoLive) requireEmptyHome(home) else check(!Files.exists(home,NOFOLLOW_LINKS))
    val stage=if(intoLive) home else Files.createDirectory(staging.resolve(".home-load-"+UUID.randomUUID()))
    val links=linkedMapOf<Path,Path>()
    val dirs=mutableListOf<HomeAttributes>()
    val buffer=ByteArray(256*1024)
    fun member(name:String):Path {
        val path=stage.resolve(name)
        require(name.isNotEmpty() && !name.startsWith("/") && name.split('/').none { it==".." || it=="." || it.isEmpty() } &&
                path.startsWith(stage) && path!=stage)
        return path
    }
    try {
        val stream=HomeReader(disk,image)
        stream.use {
            val plain=image.stream().newDecryptingStream(stream,image.id.toByteArray())
            DataInputStream(BufferedInputStream(plain,65536)).use { input ->
                check(input.readInt()==HOME_MAGIC)
                var left=image.bytes
                while(true) {
                    val kind=input.readUnsignedByte()
                    if(kind==0) break
                    val name=input.readUTF()
                    val path=if(kind==DIRECTORY && name.isEmpty() && dirs.isEmpty()) stage else member(name)
                    val metadata=HomeAttributes(path,input.readInt(),input.readLong())
                    when(kind) {
                        DIRECTORY -> {
                            if(path!=stage) Files.createDirectory(path)
                            dirs.add(metadata)
                        }
                        REGULAR -> {
                            var size=input.readLong()
                            check(size in 0..left)
                            FileChannel.open(path,StandardOpenOption.WRITE,StandardOpenOption.CREATE_NEW).use { channel ->
                                val output=Channels.newOutputStream(channel)
                                while(size>0) {
                                    val n=input.read(buffer,0,min(size,buffer.size.toLong()).toInt())
                                    check(n>0)
                                    output.write(buffer,0,n)
                                    size-=n
                                    left-=n
                                    progress(image.bytes-left)
                                }
                                channel.force(true)
                            }
                            metadata.apply()
                        }
                        LINK -> check(links.put(path,path.fileSystem.getPath(input.readUTF()))==null)
                        HARD -> {
                            val target=member(input.readUTF())
                            check(Files.isRegularFile(target,NOFOLLOW_LINKS))
                            try {
                                Files.createLink(path,target)
                            } catch(_:IOException) {
                                // Some Android policies deny hard links. Keep the bytes
                                // in that case, still refusing a preexisting path.
                                Files.copy(target,path,NOFOLLOW_LINKS)
                                FileChannel.open(path,StandardOpenOption.READ).use { it.force(true) }
                                metadata.apply()
                            }
                        }
                        else -> error("Unknown Home entry.")
                    }
                }
                check(input.read()==-1 && dirs.isNotEmpty() && left==0L)
            }
        }
        links.forEach { (path,target) -> Files.createSymbolicLink(path,target) }
        dirs.asReversed().forEach { it.apply() }
        if(!intoLive) Files.move(stage,home,StandardCopyOption.ATOMIC_MOVE)
    } finally {
        if(!intoLive) runCatching { discardPrivateHome(stage) }
    }
}
