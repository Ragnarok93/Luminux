package app.luminux.android

import android.content.Context
import android.os.Build
import org.apache.commons.compress.archivers.zip.ZipFile
import org.json.JSONObject
import java.io.*
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.security.MessageDigest

internal const val CANVAS = "canvas"
internal const val SYSTEM = "system"
private val packageId = Regex("[a-f0-9]{64}")
private val libraryName = Regex("[a-zA-Z0-9_+][a-zA-Z0-9_.+-]{0,126}\\.so(\\.[0-9]+)*")
internal enum class Family(val title:String,val code:Int) {
    ADRENO("Adreno",1), XCLIPSE("Xclipse",2)
}

internal data class Driver(val id:String,val name:String,val detail:String,
                           val family:Family?=null,val lib:String="",val api:Int=26) {
    fun issue(hardware:Family?,sdk:Int=Build.VERSION.SDK_INT):String? = when {
        sdk<api -> "Needs Android API $api or newer"
        family!=null && hardware!=null && family!=hardware -> "Needs ${family.title} hardware"
        else -> null
    }
}
internal val canvasDriver=Driver(CANVAS,"Android default","Standard desktop viewer")
internal val systemDriver=Driver(SYSTEM,"System Vulkan","Use the phone’s Vulkan driver",api=27)
internal fun driverStore(context:Context)=DriverStore(File(context.noBackupFilesDir,"graphics"))
internal fun driverKey(item:Installed)="driver-"+item.folder.name
internal fun savedDriver(context:Context,item:Installed):String =
    context.getSharedPreferences("desktops",Context.MODE_PRIVATE)
        .getString(driverKey(item),item.driver) ?: CANVAS

// Adapted from DroidDeck TurnipDriver's staged ADPKG import and Bionic checks.
// Store immutable content by digest. A label or archive path is never a directory ID.
internal class DriverStore(private val root:File) {
    private fun copy(input:InputStream,file:File,limit:Long):Long {
        var total=0L
        val buffer=ByteArray(65536)
        file.outputStream().use { output ->
            while(true) {
                val n=input.read(buffer)
                if(n<0) break
                total+=n
                require(total<=limit) { "Driver package exceeds the size limit." }
                output.write(buffer,0,n)
            }
        }
        return total
    }

    fun importZip(input:InputStream):Driver {
        check(root.isDirectory || root.mkdirs())
        val work=Files.createTempDirectory(root.toPath(),".import-").toFile()
        try {
            val source=File(work,"package.zip")
            copy(input,source,128*MIB)
            val stage=File(work,"files").also { check(it.mkdir()) }
            var budget=256*MIB
            val names=mutableSetOf<String>()
            ZipFile.builder().setFile(source).get().use { archive ->
                val entries=archive.entries
                var count=0
                while(entries.hasMoreElements()) {
                    val e=entries.nextElement()
                    val parts=e.name.trimEnd('/').split('/')
                    require(++count<=96 && !e.isUnixSymlink && parts.size<=6 &&
                        parts.all { it.isNotBlank() && it!="." && it!=".." && '\\' !in it && ':' !in it }) {
                        "Invalid driver archive paths or too many files."
                    }
                    if(e.isDirectory) continue
                    val name=parts.last()
                    if(name!="meta.json" && !libraryName.matches(name)) continue
                    require(names.add(name.lowercase())) { "Duplicate library or metadata." }
                    val target=File(stage,name)
                    val size=archive.getInputStream(e).use {
                        copy(it,target,if(name=="meta.json") minOf(budget,65536L) else budget)
                    }
                    require(size==e.size && size>0) { "Incomplete driver package." }
                    budget-=size
                    check(target.setReadOnly())
                }
            }
            val id=digest(stage)
            val info=parse(stage,id)
            val dest=File(root,id)
            synchronized(lock) {
                if(!dest.exists()) Files.move(stage.toPath(),dest.toPath(),ATOMIC_MOVE)
                else check(verify(id)!=null) { "Previously installed copy is damaged." }
            }
            return info
        } finally { removeTree(work) }
    }

    private fun parse(dir:File,id:String):Driver {
        val meta=File(dir,"meta.json")
        require(Files.isRegularFile(meta.toPath(),NOFOLLOW_LINKS) && meta.length() in 1..65536L) {
            "Choose an Android driver ZIP containing meta.json."
        }
        val data=JSONObject(meta.readText())
        require(data.optInt("schemaVersion",1)==1 && data.optString("kind") !in listOf("linux-vulkan-icd","wayland-game-driver")) {
            "Use the Android package. Linux and Wayland builds are incompatible."
        }
        val lib=data.optString("libraryName")
        require(libraryName.matches(lib) && Files.isRegularFile(File(dir,lib).toPath(),NOFOLLOW_LINKS)) {
            "Driver library is missing or invalid."
        }
        val name=data.optString("name").trim()
        val version=data.optString("driverVersion").take(48)
        val api=if(data.has("minApi")) data.getInt("minApi") else 27
        require(name.length in 1..160 && api in 1..999 && (name+version).none {
            it.isISOControl() || Character.getType(it)==Character.FORMAT.toInt()
        }) { "Invalid driver metadata." }
        val hint="$name $lib ${data.optString("vendor")} ${data.optString("description")}".lowercase()
        val family=when {
            "xclipse" in hint || "vulkan.radeon" in hint || "radv" in hint -> Family.XCLIPSE
            listOf("turnip","freedreno","adreno","qualcomm").any { it in hint } -> Family.ADRENO
            else -> error("Choose an Adreno or Xclipse driver.")
        }
        return Driver(id,name,listOf(family.title,version,id.take(8)).filter { it.isNotBlank() }.joinToString(" · "),
            family,lib,maxOf(27,api))
    }

    private fun digest(dir:File):String {
        val hash=MessageDigest.getInstance("SHA-256")
        var budget=256*MIB
        val bytes=ByteArray(65536)
        val files=checkNotNull(dir.listFiles()).sortedBy { it.name }
        require(files.size in 2..96) { "Choose an Android ZIP containing meta.json and its driver library." }
        for(file in files) {
            require((file.name=="meta.json" || libraryName.matches(file.name)) &&
                Files.isRegularFile(file.toPath(),NOFOLLOW_LINKS))
            val length=file.length()
            require(length in 1..budget)
            budget-=length
            hash.update("${file.name}:$length:".toByteArray())
            file.inputStream().buffered().use { stream ->
                if(file.name!="meta.json") {
                    val hdr=ByteArray(64)
                    DataInputStream(stream).readFully(hdr)
                    require(hdr.take(7)==listOf<Byte>(127,69,76,70,2,1,1) &&
                        hdr[16]==3.toByte() && hdr[17]==0.toByte() && hdr[18]==183.toByte() && hdr[19]==0.toByte()) {
                        "Only ARM64 Android shared libraries are supported."
                    }
                    hash.update(hdr)
                }
                var suffix=""
                while(true) {
                    val n=stream.read(bytes)
                    if(n<0) break
                    hash.update(bytes,0,n)
                    if(file.name!="meta.json") {
                        val chunk=suffix+String(bytes,0,n,Charsets.ISO_8859_1)
                        require("libc.so.6\u0000" !in chunk && "ld-linux-aarch64.so.1" !in chunk) {
                            "This is a Linux library. Choose the Android driver ZIP."
                        }
                        suffix=chunk.takeLast(24)
                    }
                }
            }
        }
        return hash.digest().joinToString("") { "%02x".format(it) }
    }

    fun directory(id:String):File {
        require(packageId.matches(id))
        return File(root,id).also { require(Files.isDirectory(it.toPath(),NOFOLLOW_LINKS)) }
    }
    fun list()=listOf(canvasDriver,systemDriver)+root.listFiles().orEmpty().mapNotNull {
        runCatching { parse(directory(it.name),it.name) }.getOrNull()
    }.sortedBy { it.name }
    fun verify(id:String):Driver? = when(id) {
        SYSTEM -> systemDriver
        CANVAS -> canvasDriver
        else -> runCatching {
            val dir=directory(id)
            require(digest(dir)==id)
            parse(dir,id)
        }.getOrNull()
    }
    private companion object { val lock=Any() }
}
