package app.luminux.android

import android.app.Application
import android.net.Uri
import android.os.Build
import androidx.compose.runtime.*
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.*
import java.net.URL
import java.nio.file.*
import java.util.*
import javax.net.ssl.HttpsURLConnection
import kotlinx.coroutines.*

data class Installed(val folder: File, val name: String, val mode: Mode, val bytes: Long, val digest: String, val driver:String=CANVAS,
    val initialEnvironment:DesktopEnvironment=DesktopEnvironment.LXQT)
data class Status(val title: String, val detail: String, val running: Boolean = true, val fraction: Float? = null)

internal class Registry(val base: File) {
    fun recover() {
        check(base.isDirectory || base.mkdirs())
        base.listFiles().orEmpty().filter { it.name.startsWith(".stage-") }.forEach { removeTree(it) }
    }
    fun list(): List<Installed> = base.listFiles().orEmpty().filter {
        it.name.startsWith("linux-") && File(it,"rootfs").isDirectory && File(it,"image.properties").isFile
    }.sortedByDescending { it.lastModified() }.map { dir ->
        val p = Properties()
        File(dir,"image.properties").inputStream().use { p.load(it) }
        Installed(dir,p.getProperty("name"),Mode.valueOf(p.getProperty("mode")),p.getProperty("bytes").toLong(),p.getProperty("digest"),p.getProperty("driver",CANVAS),
            DesktopEnvironment.entries.firstOrNull { it.token==p.getProperty("initialEnvironment") } ?: DesktopEnvironment.LXQT)
    }
    fun install(spec: ImageSpec, mode: Mode, driver:String=CANVAS, work: (File)->Pair<Long,String>) {
        val id = UUID.randomUUID().toString()
        val dir = File(base,".stage-$id")
        check(dir.mkdir()) { "Cannot create installation folder." }
        try {
            val (size,digest) = work(dir)
            val meta = Properties().apply {
                if(spec==cutefishBase) setProperty("initialEnvironment",DesktopEnvironment.CUTEFISH.token)
                setProperty("name",listOf(spec.name,spec.release).joinToString(" ").trim())
                setProperty("mode",mode.name)
                setProperty("bytes",size.toString())
                setProperty("digest",digest)
                setProperty("driver",driver)
            }
            File(dir,"image.properties").outputStream().use { meta.store(it,null); it.fd.sync() }
            Files.move(dir.toPath(),File(base,"linux-$id").toPath(),StandardCopyOption.ATOMIC_MOVE)
        } finally { removeTree(dir) }
    }
}

class Installer(private val app: Application) : AndroidViewModel(app) {
    private val cache by lazy { StorageCache(app) }
    private val registry = Registry(File(app.noBackupFilesDir,"systems"))
    private val runtime by lazy { GuestRuntime(File(app.applicationInfo.nativeLibraryDir),app.cacheDir) }
    var installed by mutableStateOf(emptyList<Installed>())
        private set
    var status by mutableStateOf<Status?>(null)
        private set
    private var job: Job? = null

    init {
        viewModelScope.launch {
            runCatching { withContext(Dispatchers.IO) { synchronized(lock) {
                registry.recover()
                PackageStaging.recover(app.cacheDir)
                cache.prepare()
                registry.list()
            } } }.onSuccess { installed = it }.onFailure {
                status = Status("Storage unavailable","Check internal storage and reopen Luminux.",false)
            }
        }
    }

    fun dismiss() { if (status?.running == false) status = null }
    fun cancel() { job?.cancel() }

    private fun perform(mode: Mode, result: String, next:String="Select the system to open its terminal.", work: (Job)->Unit) {
        if (job?.isCompleted == false) return
        status = Status("Checking ${mode.label}",if (mode == Mode.CHROOT) "Approve root access when prompted." else "Checking the rootless runtime.")
        job = viewModelScope.launch {
            try {
                installed = withContext(Dispatchers.IO) {
                    val task = currentCoroutineContext().job
                    synchronized(lock) {
                        task.ensureActive()
                        check("arm64-v8a" in Build.SUPPORTED_ABIS) { "An ARM64 device is required." }
                        work(task)
                        registry.list()
                    }
                }
                status = Status(result,"The ARM64 shell ran in ${mode.label}. $next",false)
            } catch (_: CancellationException) {
                withContext(NonCancellable) {
                    installed = withContext(Dispatchers.IO) { synchronized(lock) { registry.list() } }
                    status = Status("Operation stopped","The home screen shows all completed installations.",false)
                }
            } catch (error: Exception) {
                val detail = when (error) {
                    is SecurityException -> "Access denied. Check file permissions and select the archive again."
                    is java.net.UnknownHostException, is java.net.SocketTimeoutException -> "Network unavailable or timed out. Check your connection."
                    is FileNotFoundException, is NoSuchFileException -> "Missing archive or required rootfs files. Check /bin/sh and /etc/os-release."
                    is IllegalArgumentException, is IllegalStateException -> error.message
                    else -> null
                }
                status = Status("Operation failed", (detail ?: "Could not read or prepare the filesystem (${error.javaClass.simpleName}).") +
                    " Existing installations were preserved.",false)
            }
        }
    }

    fun checkAgain(item: Installed) = perform(item.mode,"Runtime verified") { task ->
        runtime.verify(item.mode,File(item.folder,"rootfs"),false) { task.ensureActive() }
    }

    fun install(spec: ImageSpec, mode: Mode, uri: Uri?, driver:String=CANVAS) = perform(mode,"Base system installed",
        if(spec==cutefishBase) "Open the new system and choose Install Cutefish preview." else "Select the system to open its terminal.") { task ->
        registry.install(spec,mode,driver) { stage ->
            runtime.verify(mode,stage,true) { task.ensureActive() }
            task.ensureActive()
            val file = File(stage,"source.tar")
            var last = 0L
            fun report(label: String, done: Long, expected: Long) {
                task.ensureActive()
                if (done != 0L && System.nanoTime()-last < 120000000L) return
                last = System.nanoTime()
                status = Status(label,"%.1f MiB".format(done.toDouble()/MIB),
                    fraction=if (expected>0) (done.toFloat()/expected).coerceIn(0f,1f) else null)
            }
            fun read(input: InputStream) = input.use {
                stageArchive(it,file,spec) { n -> report(if(uri==null) "Downloading" else "Importing",n,spec.bytes) }
            }
            report("Preparing archive",0,spec.bytes)
            cache.prepare(spec.bytes + spec.installed)
            val key = "rootfs:" + spec.sha
            var downloaded = false
            val digest = if (uri == null) {
                require(spec in images || spec==cutefishBase)
                val restored = cache.restore(key, file, spec.bytes, spec.sha) { n ->
                    report("Checking cached archive", n, spec.bytes)
                }
                if (restored) {
                    require(file.length() == spec.bytes) { "Incomplete cached archive." }
                    spec.sha
                } else {
                    task.ensureActive()
                    downloaded = true
                    val con = URL(spec.url).openConnection() as HttpsURLConnection
                    try {
                        con.connectTimeout=15000
                        con.readTimeout=20000
                        con.instanceFollowRedirects=false
                        con.setRequestProperty("Accept-Encoding","identity")
                        check(con.responseCode == 200) { "Download failed (HTTP ${con.responseCode})." }
                        read(con.inputStream)
                    } finally { con.disconnect() }
                }
            } else {
                require(uri.scheme == "content" && spec.url.isBlank())
                read(checkNotNull(app.contentResolver.openInputStream(uri)) { "Choose the archive again." })
            }
            report("Extracting",0,spec.installed)
            val root = File(stage,"rootfs")
            val bytes = unpack(file,root) { n -> report("Extracting",n,spec.installed) }
            if (downloaded) cache.store(key, file, spec.bytes, spec.sha) { n ->
                report("Saving verified archive", n, spec.bytes)
            }
            Files.delete(file.toPath())
            task.ensureActive()
            status = Status("Testing ${mode.label}","Starting /bin/sh in the installed system.")
            runtime.verify(mode,root,false) { task.ensureActive() }
            task.ensureActive()
            bytes to digest
        }
    }
    companion object { private val lock = Any() }
}
