// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.os.Environment
import android.os.storage.StorageManager
import android.system.Os
import java.io.File
import java.nio.ByteBuffer
import java.nio.channels.FileChannel
import java.nio.file.*
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardOpenOption.*
import java.nio.file.attribute.BasicFileAttributes
import java.security.MessageDigest
import java.util.UUID
import kotlinx.coroutines.CancellationException

internal const val PORTABLE_UNAVAILABLE="Reconnect the original removable drive and check that Luminux can read and write its files."
internal const val PORTABLE_UNSAFE="Move links, special files or files with incompatible names out of your portable folders before retrying. Luminux won’t hide existing files."
internal const val PORTABLE_MOVE_FAILED="Couldn’t finish moving the portable folders. Check the original drive, free space and file names, then retry."

private val portableToken=Regex("portable:[A-Za-z0-9][A-Za-z0-9-]{0,79}")
private val portablePath=Regex("/[A-Za-z0-9_./-]+")
private val mediaFolders=listOf("Documents","Downloads","Music","Movies","Videos","Pictures")
internal fun isPortable(token:String)=portableToken.matches(token)

private data class MediaDrive(val token:String,val label:String,val path:Path)

// Only platform-provided app directories. A tree grant or arbitrary pathname
// cannot be turned into a PRoot bind. Reject duplicate filesystem IDs.
private fun mediaDrives(app:Context):Map<String,MediaDrive> {
    val storage=app.getSystemService(StorageManager::class.java) ?: return emptyMap()
    val dirs=runCatching { app.getExternalFilesDirs(null) }.getOrNull() ?: return emptyMap()
    return dirs.filterNotNull().mapNotNull { file ->
        runCatching {
            val volume=storage.getStorageVolume(file) ?: return@runCatching null
            val uuid=volume.uuid ?: return@runCatching null
            val token="portable:$uuid"
            if(!isPortable(token) || !volume.isRemovable || volume.isEmulated ||
                volume.state!=Environment.MEDIA_MOUNTED || !file.canWrite() ||
                !portablePath.matches(file.path)) return@runCatching null
            MediaDrive(token,volume.getDescription(app)+" · "+uuid,file.toPath())
        }.getOrNull()
    }.groupBy { it.token }.filterValues { it.size==1 }.mapValues { it.value.single() }
}

internal fun portableChoices(app:Context):Map<String,String> = mediaDrives(app).mapValues { it.value.label }

private fun portableStore(app:Context,item:Installed,folder:File)=PortableFolders(
    folder.toPath(),bulkChild(item),{ homeSelection(app,item).token },
    { token -> mediaDrives(app)[token]?.path },{ token -> publishPortable(app,item,token) }
)

internal fun portableSession(app:Context,item:Installed):PortableFolders? =
    if(item.mode==Mode.PROOT) portableStore(app,item,item.folder) else null

// PRoot can skip a missing bind source. The internal placeholders are
// read-only. Verify that every writable folder is present before launching.
internal fun portableStart(script:String?):String =
    "for folder in "+mediaFolders.joinToString(" ")+"; do\n"+
    "  [ -d \"/home/luminux/\$folder\" ] && [ -w \"/home/luminux/\$folder\" ] || "+
    "{ echo 'Reconnect the original Home drive and retry.' >&2; exit 125; }\n"+
    "done\n"+(script ?: "exec /bin/sh -i")

internal fun movePortable(app:Context,item:Installed,target:String,folder:File,
                          control:HomeMoveControl?=null,progress:(Long)->Unit) {
    check(item.mode==Mode.PROOT) { PORTABLE_UNAVAILABLE }
    portableStore(app,item,folder).move(target,control,progress)
}

// A generation is unique to this installation and migration. The receipt
// stays outside Linux. The external marker prevents attaching a replacement
// card whose Android volume UUID happens to match.
internal class PortableFolders(
    private val folder:Path, private val instance:String, private val current:()->String,
    private val drive:(String)->Path?, private val publish:(String)->Unit,
    private val available:(Path)->Long={ it.toFile().usableSpace }
) {
    private val home=folder.resolve("rootfs/home/luminux")
    private val receipt=folder.resolve(".portable-active")
    private val journal=folder.resolve(".portable-move")
    private val marker="Luminux-volume"
    private val buffer by lazy(LazyThreadSafetyMode.NONE) { ByteArray(128*1024) }
    private var done=0L

    private fun real(path:Path):Path {
        check(Files.isDirectory(path,NOFOLLOW_LINKS)) { PORTABLE_UNSAFE }
        return path
    }

    private fun ensureHome() {
        val root=real(folder.resolve("rootfs"))
        prepareHome(root.toFile())
    }

    private fun path(token:String,id:String,create:Boolean=false):Path {
        check(isPortable(token) && UUID.fromString(id).toString()==id &&
            instance.matches(Regex("Luminux-[A-Za-z0-9_-]{1,80}"))) { PORTABLE_UNSAFE }
        val base=drive(token) ?: error(PORTABLE_UNAVAILABLE)
        check(base.isAbsolute && base.normalize()==base && portablePath.matches(base.toString()) &&
            base.toFile().canonicalFile.toPath()==base) { PORTABLE_UNSAFE }
        val parent=real(base).resolve(instance)
        if(create && Files.notExists(parent,NOFOLLOW_LINKS)) Files.createDirectory(parent)
        val root=real(parent).resolve("Home-$id")
        if(create) {
            Files.createDirectory(root)
            write(root.resolve(marker),id)
        }
        check(read(real(root).resolve(marker))==id) { PORTABLE_UNAVAILABLE }
        return root
    }

    private fun read(file:Path):String {
        check(Files.isRegularFile(file,NOFOLLOW_LINKS))
        return Files.newInputStream(file,NOFOLLOW_LINKS).use {
            val small=ByteArray(512)
            var offset=0
            while(offset<small.size) {
                val n=it.read(small,offset,small.size-offset)
                if(n<0) break
                check(n>0)
                offset+=n
            }
            check(offset<small.size)
            String(small,0,offset,Charsets.UTF_8)
        }
    }

    private fun write(file:Path,text:String) {
        val tmp=file.resolveSibling("move-"+UUID.randomUUID())
        try {
            FileChannel.open(tmp,WRITE,CREATE_NEW).use { out ->
                val data=ByteBuffer.wrap(text.toByteArray())
                while(data.hasRemaining()) check(out.write(data)>0)
                out.force(true)
            }
            Files.move(tmp,file,ATOMIC_MOVE)
        } finally { Files.deleteIfExists(tmp) }
    }

    private fun empty(dir:Path) {
        if(Files.notExists(dir,NOFOLLOW_LINKS)) Files.createDirectory(dir)
        Files.newDirectoryStream(real(dir)).use { check(!it.iterator().hasNext()) { PORTABLE_UNSAFE } }
    }

    private fun ordinary(file:Path,attrs:BasicFileAttributes) {
        check(attrs.isRegularFile) { PORTABLE_UNSAFE }
        val links=if(System.getProperty("java.vm.name")=="Dalvik")
            Os.lstat(file.toString()).st_nlink else
            (Files.getAttribute(file,"unix:nlink",NOFOLLOW_LINKS) as Number).toLong()
        check(links==1L) { PORTABLE_UNSAFE }
    }

    // Count without following links or reading contents. Include each of the
    // six roots, even when it must be created in an otherwise empty Home.
    private fun measure(source:Path,internalSource:Boolean,control:HomeMoveControl?):Long {
        var bytes=0L
        val visitor=object:SimpleFileVisitor<Path>() {
            override fun preVisitDirectory(dir:Path,attrs:BasicFileAttributes):FileVisitResult {
                control?.scan()
                return FileVisitResult.CONTINUE
            }
            override fun visitFile(file:Path,attrs:BasicFileAttributes):FileVisitResult {
                control?.checkpoint()
                ordinary(file,attrs)
                bytes=Math.addExact(bytes,attrs.size())
                control?.scan(attrs.size())
                return FileVisitResult.CONTINUE
            }
        }
        for(name in mediaFolders) {
            control?.checkpoint()
            val src=source.resolve(name)
            if(!internalSource) empty(home.resolve(name))
            if(internalSource && Files.notExists(src,NOFOLLOW_LINKS)) control?.scan()
            else Files.walkFileTree(real(src),visitor)
        }
        return bytes
    }

    private fun hash(file:Path,out:FileChannel?=null,control:HomeMoveControl?=null,
                     progress:(Long)->Unit={}):ByteArray {
        check(Files.isRegularFile(file,NOFOLLOW_LINKS)) { PORTABLE_UNSAFE }
        val digest=MessageDigest.getInstance("SHA-256")
        Files.newInputStream(file,NOFOLLOW_LINKS).use { input ->
            while(true) {
                control?.checkpoint()
                val count=input.read(buffer)
                if(count<0) break
                check(count>0)
                digest.update(buffer,0,count)
                if(out!=null) {
                    val chunk=ByteBuffer.wrap(buffer,0,count)
                    while(chunk.hasRemaining()) {
                        control?.checkpoint()
                        check(out.write(chunk)>0)
                    }
                    control?.copied(count.toLong())
                } else control?.verified(count.toLong())
                done+=count
                progress(done)
            }
        }
        return digest.digest()
    }

    // Only ordinary directories and single-link regular file contents can be
    // represented on shared Android media. Do not follow links in either tree.
    private fun transfer(from:Path,to:Path,copy:Boolean,control:HomeMoveControl?=null,
                         progress:(Long)->Unit={}) {
        real(from)
        Files.walkFileTree(from,object:SimpleFileVisitor<Path>() {
            private fun dest(src:Path)=to.resolve(from.relativize(src))
            override fun preVisitDirectory(dir:Path,attrs:BasicFileAttributes):FileVisitResult {
                control?.checkpoint()
                if(copy) {
                    Files.createDirectory(dest(dir))
                    control?.copied(entry=true)
                }
                real(dest(dir))
                control?.verified(entry=true)
                return FileVisitResult.CONTINUE
            }
            override fun visitFile(file:Path,attrs:BasicFileAttributes):FileVisitResult {
                control?.checkpoint()
                ordinary(file,attrs)
                val target=dest(file)
                val digest=if(copy) FileChannel.open(target,CREATE_NEW,WRITE).use { out ->
                    hash(file,out,control,progress).also {
                        check(out.size()==attrs.size())
                        out.force(true)
                    }
                } else hash(file)
                control?.copied(entry=true)
                check(digest.contentEquals(hash(target,control=control,progress=progress)))
                val after=Files.readAttributes(file,BasicFileAttributes::class.java,NOFOLLOW_LINKS)
                check(after.isRegularFile && after.size()==attrs.size() &&
                    after.fileKey()==attrs.fileKey() && after.lastModifiedTime()==attrs.lastModifiedTime())
                if(copy) runCatching { Files.setLastModifiedTime(target,attrs.lastModifiedTime()) }
                control?.verified(entry=true)
                return FileVisitResult.CONTINUE
            }
        })
    }

    private fun retirePortable(root:Path) {
        for(name in mediaFolders) removeTree(root.resolve(name).toFile())
        Files.delete(root.resolve(marker))
        // Never delete unrelated files alongside the six managed folders.
        try { Files.delete(root) } catch(_:DirectoryNotEmptyException) {}
    }

    // The journal becomes a private cleanup ticket only when publication
    // did not happen. An absent or replaced card must never block launch.
    private fun reclaimAborted() {
        val prefix=".portable-aborted-"
        for(file in folder.toFile().listFiles().orEmpty()) {
            if(!file.name.startsWith(prefix)) continue
            runCatching {
                val id=file.name.removePrefix(prefix)
                val ticket=file.toPath()
                val fields=read(ticket).split('|')
                check(fields.size==4 && fields[3]==id && fields[0]!=fields[2])
                val target=fields[2]
                if(current()==target) check(read(receipt)!=id)
                // path checks the validated volume, instance, generation ID
                // and marker again on every attempt. A kill during removal
                // leaves the marker until all managed folders are gone.
                retirePortable(path(target,id))
                Files.delete(ticket)
            }
        }
    }

    // The private transaction record is written before copying. The preferences
    // commit selects the complete destination. Resume a move after process
    // death before issuing any bind or allowing an internal session to start.
    private fun finish(verify:Boolean) {
        if(Files.notExists(journal,NOFOLLOW_LINKS)) return
        val fields=read(journal).split('|')
        check(fields.size==4)
        val (before,fromId,after,toId)=fields
        check(before!=after && (before.isEmpty() || isPortable(before)) &&
            (after.isEmpty() || isPortable(after)) && UUID.fromString(toId).toString()==toId)
        val stage=folder.resolve(".portable-stage-$toId")
        val selected=current()
        if(selected==before) {
            // An aborted copy never owns any live files on the destination.
            if(after.isEmpty()) discardPrivateHome(stage)
            else try {
                retirePortable(path(after,toId))
            } catch(_:Exception) {
                Files.move(journal,folder.resolve(".portable-aborted-$toId"),ATOMIC_MOVE)
                return
            }
        } else {
            check(selected==after)
            val destination=if(after.isEmpty()) {
                real(stage)
                for(name in mediaFolders) {
                    val dir=stage.resolve(name)
                    val target=home.resolve(name)
                    if(!Files.notExists(dir,NOFOLLOW_LINKS)) {
                        empty(target)
                        Files.move(real(dir),target,ATOMIC_MOVE)
                    }
                    real(target)
                }
                Files.deleteIfExists(receipt)
                home
            } else {
                val target=path(after,toId)
                for(name in mediaFolders) real(target.resolve(name))
                write(receipt,toId)
                if(before.isEmpty()) {
                    if(Files.notExists(stage,NOFOLLOW_LINKS)) Files.createDirectory(stage)
                    real(stage)
                    // If a previous process stopped just after committing,
                    // check all six copies before retiring any originals.
                    if(verify) for(name in mediaFolders) {
                        val retired=stage.resolve(name)
                        val src=if(Files.notExists(retired,NOFOLLOW_LINKS)) home.resolve(name) else retired
                        if(!Files.notExists(src,NOFOLLOW_LINKS)) transfer(src,target.resolve(name),false)
                    }
                    for(name in mediaFolders) {
                        val original=home.resolve(name)
                        val retired=stage.resolve(name)
                        if(Files.notExists(retired,NOFOLLOW_LINKS) && !Files.notExists(original,NOFOLLOW_LINKS)) {
                            Files.move(real(original),retired,ATOMIC_MOVE)
                        }
                        empty(original)
                    }
                    // Keep the journal until retirement finishes. A kill during
                    // deletion must not leave a second internal tree behind.
                    discardPrivateHome(stage)
                }
                target
            }
            if(before.isNotEmpty()) {
                // If the source was physically removed after commit, leave it
                // untouched. It is never reused as a working folder.
                val original=runCatching { path(before,fromId) }.getOrNull()
                if(original!=null) {
                    if(verify) for(name in mediaFolders) {
                        val old=original.resolve(name)
                        if(!Files.notExists(old,NOFOLLOW_LINKS)) transfer(old,destination.resolve(name),false)
                    }
                    retirePortable(original)
                }
            }
        }
        Files.delete(journal)
        if(after.isEmpty()) Files.deleteIfExists(stage)
    }

    var activeRoot:Path?=null
        private set

    // Never make new directories or finish a migration in a running
    // session. Validate the original bind root and its generation marker.
    fun connected(bound:Path):Boolean = runCatching {
        val id=read(receipt)
        bound.fileName.toString()=="Home-$id" && bound.parent.fileName.toString()==instance &&
            read(real(bound).resolve(marker))==id &&
            mediaFolders.all { Files.isDirectory(bound.resolve(it),NOFOLLOW_LINKS) }
    }.getOrDefault(false)

    fun binds():List<String> {
        activeRoot=null
        reclaimAborted()
        if(!isPortable(current()) && Files.notExists(journal,NOFOLLOW_LINKS)) return emptyList()
        try {
            ensureHome()
            finish(true)
            val token=current()
            if(!isPortable(token)) return emptyList()
            val source=path(token,read(receipt))
            val result=mediaFolders.flatMap { name ->
                val placeholder=home.resolve(name)
                empty(placeholder)
                check(placeholder.toFile().setWritable(false,false)) { PORTABLE_UNSAFE }
                listOf("-b",real(source.resolve(name)).toString()+":/home/luminux/"+name)
            }
            activeRoot=source
            return result
        } catch(e:Exception) {
            throw IllegalStateException(if(e.message==PORTABLE_UNSAFE) PORTABLE_UNSAFE else PORTABLE_UNAVAILABLE,e)
        }
    }

    fun move(target:String,control:HomeMoveControl?=null,progress:(Long)->Unit) {
        try {
            control?.checkpoint()
            ensureHome()
            reclaimAborted()
            finish(true)
            val before=current()
            check((before.isEmpty() || isPortable(before)) && (target.isEmpty() || isPortable(target)))
            if(before==target) { binds(); return }
            val fromId=if(before.isEmpty()) "" else read(receipt)
            val source=if(before.isEmpty()) home else path(before,fromId)
            done=0L
            val total=measure(source,before.isEmpty(),control)
            control?.checkpoint()
            val space=if(target.isEmpty()) available(folder)-CACHE_RESERVE_BYTES
                else available(drive(target) ?: error(PORTABLE_UNAVAILABLE))
            check(space>=total) { HOME_NO_SPACE }
            control?.begin()
            val toId=UUID.randomUUID().toString()
            write(journal,listOf(before,fromId,target,toId).joinToString("|"))
            try {
                val dest=if(target.isEmpty()) Files.createDirectory(folder.resolve(".portable-stage-$toId"))
                    else path(target,toId,true)
                for(name in mediaFolders) {
                    control?.checkpoint()
                    val src=source.resolve(name)
                    if(before.isEmpty() && Files.notExists(src,NOFOLLOW_LINKS)) {
                        val dir=Files.createDirectory(dest.resolve(name))
                        control?.copied(entry=true)
                        real(dir)
                        control?.verified(entry=true)
                    } else transfer(src,dest.resolve(name),true,control,progress)
                }
                // A remounted card can now have a different path. Never
                // publish or retire files from a new generation mid-copy.
                if(target.isNotEmpty()) check(path(target,toId)==dest) { PORTABLE_UNAVAILABLE }
                if(before.isNotEmpty()) check(path(before,fromId)==source) { PORTABLE_UNAVAILABLE }
                for(name in mediaFolders) real(dest.resolve(name))
                check(done==Math.multiplyExact(total,2L))
                control?.commit()
                publish(target)
            } finally {
                control?.cleanup()
                finish(false)
            }
        } catch(e:CancellationException) { throw e }
        catch(e:Exception) {
            val reason=when(e.message) {
                PORTABLE_UNAVAILABLE -> PORTABLE_UNAVAILABLE
                PORTABLE_UNSAFE -> PORTABLE_UNSAFE
                HOME_NO_SPACE -> HOME_NO_SPACE
                else -> PORTABLE_MOVE_FAILED
            }
            throw IllegalStateException(reason,e)
        }
    }
}
