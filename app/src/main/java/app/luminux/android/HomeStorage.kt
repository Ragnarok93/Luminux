// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Context
import android.content.SharedPreferences
import android.system.Os
import android.system.OsConstants
import androidx.compose.runtime.mutableStateMapOf
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.Path
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.util.Base64
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal fun isHomeSocket(path:Path)=OsConstants.S_ISSOCK(Os.lstat(path.toString()).st_mode)

private const val HOME_TREE="home-tree"
private const val HOME_PENDING="home-pending"
private const val HOME_LIVE="live-home-v1"
private const val HOME_IMAGE="home-image"
private const val HOME_ERROR="home-error"

internal data class HomeSelection(val token:String,val pending:String?,val error:String?,val live:Boolean=false) {
    val destination get()=pending ?: token
    val legacy get()=token.isNotEmpty() && !live && !isPortable(token)
    val needsSave get()=legacy || pending!=null
}
private fun selection(p:SharedPreferences)=HomeSelection(
    p.getString(HOME_TREE,null).orEmpty(),p.getString(HOME_PENDING,null),p.getString(HOME_ERROR,null),p.contains(HOME_LIVE)
)

internal fun homeSelection(app:Context,item:Installed)=selection(storagePreferences(app,item))

// A previous release's transfer-folder grant is not consent to move private
// Linux files. Only an explicit Home selection creates this descriptor.
private fun SharedPreferences.image():HomeImage? {
    val values=getString(HOME_IMAGE,null)?.split('|') ?: return null
    check(values.size==4)
    return HomeImage(values[0],values[1].toInt(),values[2].toLong(),Base64.getDecoder().decode(values[3]))
}

internal fun SharedPreferences.liveRef()=getString(HOME_LIVE,null)?.let { LiveRef.parse(it) }

internal fun publishPortable(app:Context,item:Installed,target:String) {
    require(item.mode==Mode.PROOT && (target.isEmpty() || isPortable(target)))
    storagePreferences(app,item).publish(target,null)
}

private fun SharedPreferences.publish(token:String,volume:HomeImage?,live:LiveRef?=null) {
    require(listOf(volume!=null,live!=null,isPortable(token)).count { it }==if(token.isEmpty()) 0 else 1)
    val rollback=edit()
    for(key in listOf(HOME_TREE,HOME_IMAGE,HOME_LIVE,HOME_PENDING,HOME_ERROR,"bulkTree"))
        rollback.putString(key,getString(key,null))
    // All fields and the new key must reach disk before retiring the old copy.
    val ref=volume?.run { listOf(id,parts,bytes,Base64.getEncoder().encodeToString(key)).joinToString("|") }
    checkedSave(edit().putString(HOME_TREE,token).putString(HOME_IMAGE,ref)
        .putString(HOME_LIVE,live?.encode())
        .putString("bulkTree",if(isPortable(token)) "" else token).remove(HOME_PENDING).remove(HOME_ERROR),rollback)
}

internal const val LEGACY_PORTABLE="This installation uses a 0.7.106 Home archive. In Storage settings, choose Use internal storage to restore it once before switching to removable folders."
internal fun storageError(e:Exception)=e.message?.takeIf { it in setOf(HOME_LOST,HOME_SAVE_FAILED,
    LIVE_UNAVAILABLE,LIVE_MOVE_ERROR,LIVE_REQUIRES_ROOT,PORTABLE_UNSAFE,PORTABLE_UNAVAILABLE,
    PORTABLE_MOVE_FAILED,LEGACY_PORTABLE) } ?: HOME_SAVE_FAILED

internal const val HOME_INTERRUPTED="The chroot terminal stopped without confirming that every background job finished. Home hasn’t moved. Once those jobs stop, retry the move in Storage settings."
internal const val HOME_LOST="Couldn’t open Home. Reconnect the original drive, grant access to the same folder and check free internal space. No empty Home was created."
internal const val HOME_SAVE_FAILED="Couldn’t save Home to the selected folder. Reconnect the drive and retry in Storage settings."

// The stopped installation is the transaction boundary. All paths here are
// under one installation. Never enter a guest symlink to find a working tree.
internal class HomeStorage(
    private val folder:File,
    private val prefs:SharedPreferences,
    private val live:LiveVolumes?=null,
    private val disk:(String,Boolean)->HomeDisk
) {
    constructor(app:Context,item:Installed,folder:File=item.folder):
        this(folder,storagePreferences(app,item),
            if(item.mode==Mode.CHROOT) AndroidVolumes(app,item,folder) else null,{ token,create ->
            ExternalBulk(app.contentResolver,token,item).homeDisk(create)
        })

    private val root=File(folder,"rootfs").toPath()
    private val parent=root.resolve("home")
    private val home=parent.resolve("luminux")

    // The ID in private preferences determines which side of the move won.
    // Recover before *any* launcher can recreate an empty mount point.
    fun recover() {
        if(folder.listFiles()?.any { it.name.startsWith(".home-source-") || it.name.startsWith(".home-return-") }==true)
            prepare()
    }

    private fun prepare() {
        check(Files.isDirectory(root,NOFOLLOW_LINKS))
        if(Files.notExists(parent,NOFOLLOW_LINKS)) Files.createDirectory(parent)
        check(Files.isDirectory(parent,NOFOLLOW_LINKS))
        val selected=prefs.liveRef()?.id
        for(entry in checkNotNull(folder.listFiles())) {
            val match=Regex("[.]home-(source|return)-([0-9a-f-]{36})").matchEntire(entry.name) ?: continue
            val id=UUID.fromString(match.groupValues[2])
            val source=match.groupValues[1]=="source"
            val path=entry.toPath()
            check(Files.isDirectory(path,NOFOLLOW_LINKS))
            if(if(source) selected==id else selected!=null) {
                check(selected==id)
                discardPrivateHome(path)
            } else {
                check(selected==null && (source || selection(prefs).token.isEmpty()))
                if(!Files.notExists(home,NOFOLLOW_LINKS)) requireEmptyHome(home)
                Files.move(path,home,ATOMIC_MOVE)
            }
        }
        // Only directories created outside the guest by a completed detach
        // can be collected. A live or interrupted local Home always wins.
        folder.listFiles().orEmpty().filter {
            it.name.matches(Regex("[.](?:retired-home|home-load)-[0-9a-f-]{36}"))
        }.forEach { runCatching { discardPrivateHome(it.toPath()) } }
    }

    private fun moveLive(volumes:LiveVolumes,previous:HomeSelection,target:String,progress:(Long)->Unit) {
        val old=prefs.liveRef()
        val archive=prefs.image()
        check((old!=null)==previous.live && (archive!=null)==previous.legacy)
        if(old!=null && previous.token==target) {
            // Re-granting the same drive must never duplicate its contents.
            volumes.mounted(target,old,false) { check(Files.isDirectory(it,NOFOLLOW_LINKS)) }
            prefs.publish(target,null,old)
            return
        }
        if(old!=null && !Files.notExists(home,NOFOLLOW_LINKS)) requireEmptyHome(home)
        if(old==null && archive==null && Files.notExists(home,NOFOLLOW_LINKS)) Files.createDirectory(home)
        fun populate(dst:Path):Map<String,String> {
            if(old!=null) return volumes.mounted(previous.token,old,false) { src -> copyHome(src,dst,progress) }
            // A retained working directory from an interrupted 106 save
            // is newer than the corresponding external snapshot.
            if(!Files.notExists(home,NOFOLLOW_LINKS)) return copyHome(home,dst,progress)
            loadHome(dst,disk(previous.token,false),checkNotNull(archive),progress,intoLive=true)
            return copyHome(dst,null,progress)
        }
        val next=if(target.isNotEmpty()) LiveRef() else null
        if(next!=null) {
            var published=false
            try {
                val manifest=volumes.mounted(target,next,true,::populate)
                volumes.mounted(target,next,false) { path ->
                    check(manifest==copyHome(path,null,progress))
                }
                // The source stays intact under a recoverable name until
                // the new ID and key have been committed together.
                if(old==null && !Files.notExists(home,NOFOLLOW_LINKS))
                    Files.move(home,folder.toPath().resolve(".home-source-"+next.id),ATOMIC_MOVE)
                prefs.publish(target,null,next)
                published=true
            } finally {
                if(!published) runCatching { volumes.discard(target,next) }
                recover()
            }
        } else {
            val stage=Files.createDirectory(folder.toPath().resolve(".home-return-"+checkNotNull(old).id))
            try {
                check(populate(stage)==copyHome(stage,null,progress))
                if(!Files.notExists(home,NOFOLLOW_LINKS)) requireEmptyHome(home)
                prefs.publish("",null)
            } finally {
                // Never delete the verified stage once the commit succeeded.
                recover()
            }
        }
        if(old!=null) runCatching { volumes.discard(previous.token,old) }
        if(archive!=null) runCatching { archive.discard(disk(previous.token,false)) }
    }

    private fun open(progress:(Long)->Unit,changing:Boolean) {
        prepare()
        val choice=selection(prefs)
        val image=prefs.image()
        check((image==null)==choice.token.isEmpty())
        if(!Files.notExists(home,NOFOLLOW_LINKS)) {
            check(Files.isDirectory(home,NOFOLLOW_LINKS))
            // A retained working copy after an interruption is authoritative.
            // It may also be moved to a different drive without the old one.
            if(!changing && image!=null) disk(choice.token,false)
        } else if(image!=null) {
            check(folder.usableSpace-CACHE_RESERVE_BYTES>=image.bytes)
            loadHome(home,disk(choice.token,false),image,progress,folder.toPath())
        } else Files.createDirectory(home)
    }

    fun start(progress:(Long)->Unit={}) {
        recover()
        val choice=selection(prefs)
        if(choice.token.isEmpty() || isPortable(choice.token)) return
        if(choice.live) {
            prepare()
            checkNotNull(prefs.liveRef()) { LIVE_UNAVAILABLE }
            if(Files.notExists(home,NOFOLLOW_LINKS)) Files.createDirectory(home)
            requireEmptyHome(home)
            return
        }
        if(live!=null) {
            // Stream an existing .lxh archive straight to the live filesystem.
            move(choice.token,progress)
            return
        }
        try {
            open(progress,false)
        } catch(_:Exception) {
            throw IllegalStateException(HOME_LOST)
        }
    }

    fun move(target:String,progress:(Long)->Unit={}) {
        val previous=selection(prefs)
        if(previous.live || (live!=null && target.isNotEmpty())) {
            try {
                prepare()
                moveLive(checkNotNull(live),previous,target,progress)
            } catch(e:Exception) {
                prefs.edit().putString(HOME_ERROR,LIVE_MOVE_ERROR).apply()
                throw IllegalStateException(LIVE_MOVE_ERROR,e)
            }
            return
        }
        try {
            open(progress,true)
            val old=prefs.image()
            if(target.isEmpty()) {
                prefs.publish("",null)
            } else {
                val storage=disk(target,true)
                val image=saveHome(home,storage,progress=progress)
                try {
                    // Sparse guest images become ordinary files on restore.
                    // Never retire an image too large to fit back on the device.
                    check(image.bytes<=folder.totalSpace-CACHE_RESERVE_BYTES)
                    prefs.publish(target,image)
                } catch(e:Exception) {
                    image.discard(storage)
                    throw e
                }
                // Atomic sibling-volume rename before cleanup. A crash must
                // never leave a half-deleted tree at the normal HOME path.
                val retired=File(folder,".retired-home-"+UUID.randomUUID()).toPath()
                Files.move(home,retired,ATOMIC_MOVE)
                runCatching { discardPrivateHome(retired) }
            }
            if(old!=null) runCatching { old.discard(disk(previous.token,false)) }
        } catch(e:Exception) {
            val message=if(Files.isDirectory(root,NOFOLLOW_LINKS) && Files.isDirectory(parent,NOFOLLOW_LINKS) &&
                Files.isDirectory(home,NOFOLLOW_LINKS)) HOME_SAVE_FAILED else HOME_LOST
            prefs.edit().putString(HOME_ERROR,message).apply()
            throw IllegalStateException(message,e)
        }
    }
}

internal object Homes {
    val working=mutableStateMapOf<File,String>()
    private val access=mutableMapOf<File,Mutex>()

    // Serialize a Home move with any Android file copy still
    // finishing after a guest exit. Never import into a detached Home.
    private fun gate(item:Installed)=access.getOrPut(item.folder) { Mutex() }
    suspend fun <T> transfer(item:Installed,block:suspend ()->T):T = gate(item).withLock {
        val session=Sessions.live[item.folder]
        check(session!=null && session.exit==null && !session.ending && item.folder !in working)
        withContext(Dispatchers.IO) { block() }
    }

    // Entry points run on the main dispatcher. Reserve the instance before
    // suspension and finish transactions even if Android recreates the dialog.
    suspend fun release(item:Installed):HomeRelease = gate(item).withLock {
        withContext(Dispatchers.IO) { MountedHomes.finish(item) }
    }

    fun interrupted(app:Context,item:Installed) {
        storagePreferences(app,item).edit().putString(HOME_ERROR,HOME_INTERRUPTED).apply()
    }

    fun cancelPending(app:Context,item:Installed) {
        if(item.folder !in working && !Sessions.opening)
            storagePreferences(app,item).edit().remove(HOME_PENDING).apply()
    }

    suspend fun change(app:Context,item:Installed,target:String) {
        val session=Sessions.live[item.folder]
        check(!Sessions.opening && item.folder !in working && session?.ending!=true) {
            "Wait for the current Home operation to finish."
        }
        if(session!=null && session.exit==null) {
            val prefs=storagePreferences(app,item)
            val pending=target.takeIf { it!=selection(prefs).token }
            prefs.edit().putString(HOME_PENDING,pending).remove(HOME_ERROR).apply()
            return
        }
        save(app,item,target)
    }

    suspend fun save(app:Context,item:Installed,target:String) {
        check(item.folder !in working)
        working[item.folder]="Saving Home…"
        try {
            withContext(NonCancellable) {
                gate(item).withLock {
                    withContext(Dispatchers.IO) {
                        var last=-1L
                        val progress:(Long)->Unit={ bytes ->
                            val mib=bytes/MIB
                            if(mib!=last) {
                                last=mib
                                working[item.folder]="Moving and verifying Home · $mib MiB processed"
                            }
                        }
                        if(item.mode==Mode.PROOT && homeSelection(app,item).legacy && target.isNotEmpty()) error(LEGACY_PORTABLE)
                        if(isPortable(target) || isPortable(homeSelection(app,item).token))
                            movePortable(app,item,target,item.folder,progress)
                        else HomeStorage(app,item).move(target,progress)
                    }
                }
            }
        } finally {
            working.remove(item.folder)
        }
    }
}
