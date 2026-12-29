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
private const val HOME_IMAGE="home-image"
private const val HOME_ERROR="home-error"

internal data class HomeSelection(val token:String,val pending:String?,val error:String?) {
    val destination get()=pending ?: token
    val needsSave get()=token.isNotEmpty() || pending!=null
}
private fun selection(p:SharedPreferences)=HomeSelection(
    p.getString(HOME_TREE,null).orEmpty(),p.getString(HOME_PENDING,null),p.getString(HOME_ERROR,null)
)

internal fun homeSelection(app:Context,item:Installed)=selection(storagePreferences(app,item))

// A previous release's transfer-folder grant is not consent to move private
// Linux files. Only an explicit Home selection creates this descriptor.
private fun SharedPreferences.image():HomeImage? {
    val values=getString(HOME_IMAGE,null)?.split('|') ?: return null
    check(values.size==4)
    return HomeImage(values[0],values[1].toInt(),values[2].toLong(),Base64.getDecoder().decode(values[3]))
}

private fun SharedPreferences.publish(token:String,volume:HomeImage?) {
    require(token.isEmpty()==(volume==null))
    val rollback=edit()
    for(key in listOf(HOME_TREE,HOME_IMAGE,HOME_PENDING,HOME_ERROR,"bulkTree"))
        rollback.putString(key,getString(key,null))
    // All fields and the new key must reach disk before retiring the old copy.
    val ref=volume?.run { listOf(id,parts,bytes,Base64.getEncoder().encodeToString(key)).joinToString("|") }
    checkedSave(edit().putString(HOME_TREE,token).putString(HOME_IMAGE,ref)
        .putString("bulkTree",token).remove(HOME_PENDING).remove(HOME_ERROR),rollback)
}

internal const val HOME_INTERRUPTED="The chroot terminal stopped without confirming that every background job finished. Home is still on this device. Once those jobs stop, retry saving in Storage settings."
internal const val HOME_LOST="Couldn’t open Home. Reconnect the original drive, grant access to the same folder and check free internal space. No empty Home was created."
internal const val HOME_SAVE_FAILED="Home wasn’t saved to the selected folder. Your working files are safe on this device. Reconnect the drive and retry in Storage settings, or choose internal storage."

// The stopped installation is the transaction boundary. All paths here are
// under one installation. Never enter a guest symlink to find a working tree.
internal class HomeStorage(
    private val folder:File,
    private val prefs:SharedPreferences,
    private val disk:(String,Boolean)->HomeDisk
) {
    constructor(app:Context,item:Installed,folder:File=item.folder):
        this(folder,storagePreferences(app,item),{ token,create ->
            ExternalBulk(app.contentResolver,token,item).homeDisk(create)
        })

    private val root=File(folder,"rootfs").toPath()
    private val parent=root.resolve("home")
    private val home=parent.resolve("luminux")

    private fun prepare() {
        check(Files.isDirectory(root,NOFOLLOW_LINKS))
        if(Files.notExists(parent,NOFOLLOW_LINKS)) Files.createDirectory(parent)
        check(Files.isDirectory(parent,NOFOLLOW_LINKS))
        // Only directories created outside the guest by a completed detach
        // can be collected. A live or interrupted local Home always wins.
        folder.listFiles().orEmpty().filter {
            it.name.matches(Regex("[.](?:retired-home|home-load)-[0-9a-f-]{36}"))
        }.forEach { runCatching { discardPrivateHome(it.toPath()) } }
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
        if(selection(prefs).token.isEmpty()) return
        try {
            open(progress,false)
        } catch(_:Exception) {
            throw IllegalStateException(HOME_LOST)
        }
    }

    fun move(target:String,progress:(Long)->Unit={}) {
        val previous=selection(prefs)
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

    // Serialize the final Home snapshot with any Android file copy still
    // finishing after a guest exit. Never import into a detached Home.
    private fun gate(item:Installed)=access.getOrPut(item.folder) { Mutex() }
    suspend fun <T> transfer(item:Installed,block:suspend ()->T):T = gate(item).withLock {
        val session=Sessions.live[item.folder]
        check(session!=null && session.exit==null && !session.ending && item.folder !in working)
        withContext(Dispatchers.IO) { block() }
    }

    // Entry points run on the main dispatcher. Reserve the instance before
    // suspension and finish transactions even if Android recreates the dialog.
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
                        HomeStorage(app,item).move(target) { bytes ->
                            val mib=bytes/MIB
                            if(mib!=last) {
                                last=mib
                                working[item.folder]="Moving and verifying Home · $mib MiB processed"
                            }
                        }
                    }
                }
            }
        } finally {
            working.remove(item.folder)
        }
    }
}
