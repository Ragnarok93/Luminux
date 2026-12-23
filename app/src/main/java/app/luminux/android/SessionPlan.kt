package app.luminux.android

import android.content.Context
import android.net.ConnectivityManager
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardCopyOption.*
import java.util.UUID

enum class Task(val title:String) {
    SHELL("Terminal"), REFRESH("Refresh packages"), INSTALL("Install packages"),
    SETUP("Install Xfce"), DESKTOP("Start Xfce")
}

data class Command(val args:List<String>,val env:List<String>,val screen:File? = null)
internal fun packages(alpine:Boolean, names:String):String {
    val list=names.trim().split(Regex("\\s+"))
    require(list.size in 1..20 && list.all { it.matches(Regex("[a-z0-9][a-z0-9.+_-]{0,79}")) }) {
        "Use space-separated package names without options."
    }
    return (if(alpine) "apk add " else "apt-get install -y ") + list.joinToString(" ")
}

internal fun prepareHome(root:File) {
    var current=root.toPath()
    for(part in listOf("home","luminux")) {
        current=current.resolve(part)
        if (!Files.exists(current,NOFOLLOW_LINKS)) Files.createDirectory(current)
        check(Files.isDirectory(current,NOFOLLOW_LINKS)) { "Guest home must be a real directory." }
    }
}

// Never follow guest links when preparing files from the Android side.
internal fun updateResolver(root:File, servers:List<String>) {
    if(servers.isEmpty()) return
    val etc=File(root,"etc").toPath()
    require(Files.isDirectory(etc,NOFOLLOW_LINKS))
    val dest=etc.resolve("resolv.conf")
    val marker="# Managed by Luminux"
    if (Files.exists(dest,NOFOLLOW_LINKS)) {
        if (!Files.isRegularFile(dest,NOFOLLOW_LINKS) || Files.size(dest)>4096) return
        val old=dest.toFile().readText()
        if (old.isNotBlank() && !old.startsWith(marker) && old.lineSequence().any {it.trim().startsWith("nameserver ")}) return
    }
    val tmp=Files.createTempFile(etc,".dns","")
    try {
        tmp.toFile().writeText(marker+"\n"+servers.take(3).joinToString("") { "nameserver $it\n" })
        Files.move(tmp,dest,ATOMIC_MOVE,REPLACE_EXISTING)
    } finally { Files.deleteIfExists(tmp) }
}

internal fun plan(context:Context,item:Installed,task:Task,names:String):Command {
    val root=File(item.folder,"rootfs")
    val libs=File(context.applicationInfo.nativeLibraryDir)
    val manager=GuestRuntime(libs,context.cacheDir)
    val shell=task==Task.SHELL
    val desktop=task==Task.DESKTOP
    val alpine=item.digest==images.first().sha
    if(!shell) require(images.any {it.sha==item.digest}) { "Use the terminal for this custom image." }
    if(task==Task.SETUP || desktop) require(alpine)
    prepareHome(root)
    val network=context.getSystemService(ConnectivityManager::class.java)
    val servers=network.activeNetwork?.let {network.getLinkProperties(it)}?.dnsServers.orEmpty()
        .mapNotNull { it.hostAddress?.substringBefore('%') }
    updateResolver(root,servers)
    if(shell && item.mode==Mode.CHROOT) {
        val path=System.getenv("PATH") ?: "/system/bin:/system/xbin"
        return Command(manager.chroot(root,"shell"),listOf("PATH=$path","TERM=xterm-256color"))
    }
    fun script(name:String)=context.assets.open("$name.sh").bufferedReader().use {it.readText()}
    val command=when(task) {
        Task.SHELL -> null
        Task.REFRESH -> if(alpine) "apk update" else "apt-get update"
        Task.INSTALL -> packages(alpine,names)
        Task.SETUP -> {
            check(root.usableSpace>1024*MIB) { "Free at least 1 GiB before installing Xfce." }
            script("provision")
        }
        Task.DESKTOP -> {
            check(File(root,"usr/bin/Xvnc").exists()) { "Install Xfce first." }
            script("desktop")
        }
    }
    val tmp=if(desktop) File(context.filesDir,"display-"+UUID.randomUUID()).also {
        check(it.mkdir() && File(it,"screen").path.toByteArray().size < 108)
    } else null
    val argv=mutableListOf(File(libs,"libproot.so").path,"--kill-on-exit","-r",root.path,"-w",if(shell) "/home/luminux" else "/")
    if(!shell && !desktop) argv.add("-0")
    if(desktop) argv.addAll(listOf("-i","1000:1000","-b","${tmp!!.path}:/tmp"))
    for(path in listOf("/proc","/dev/null","/dev/zero","/dev/random","/dev/urandom","/dev/ptmx","/dev/pts")) {
        if(File(path).exists()) argv.addAll(listOf("-b",path))
    }
    argv.addAll(if(command==null) listOf("/bin/sh","-i") else listOf("/bin/sh","-ec",command))
    return Command(argv,listOf("PROOT_LOADER=${libs.path}/libproot-loader.so",
        "PROOT_TMP_DIR=${context.cacheDir.path}","HOME=/home/luminux","TERM=xterm-256color",
        "LANG=C.UTF-8","SHELL=/bin/sh","PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),tmp)
}
