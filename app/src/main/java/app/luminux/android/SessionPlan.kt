package app.luminux.android

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.nio.file.attribute.PosixFilePermissions
import java.nio.file.Files
import java.nio.file.LinkOption.NOFOLLOW_LINKS
import java.nio.file.StandardOpenOption.CREATE_NEW
import java.util.UUID

enum class Task(val title:String) {
    SHELL("Terminal"), REFRESH("Refresh packages"), INSTALL("Install packages"),
    SETUP("Install LXQt"), DESKTOP("Start LXQt")
}

enum class DesktopEnvironment(val label:String,val token:String,val panel:String) {
    LXQT("LXQt","lxqt","lxqt-panel"), XFCE("Xfce","xfce","xfce4-panel"),
    PLASMA("KDE Plasma","plasma","plasmashell"),
    CUTEFISH("Cutefish preview","cutefish","lxqt-panel")
}

// These are application profiles, never executable strings from an archive.
enum class DesktopProfile(val label:String,val token:String,val server:String,private val baseFreeGiB:Int) {
    ALPINE("Alpine 3.24","alpine","Xvnc",1),
    DEBIAN("Debian 13","debian","Xtigervnc",2),
    UBUNTU("Ubuntu 24.04","ubuntu","Xtigervnc",2);

    val musl get()=this==ALPINE
    val environments get()=when(this) {
        ALPINE -> listOf(DesktopEnvironment.LXQT)
        DEBIAN -> DesktopEnvironment.entries
        UBUNTU -> listOf(DesktopEnvironment.LXQT,DesktopEnvironment.XFCE,DesktopEnvironment.PLASMA)
    }
    fun freeGiB(desktop:DesktopEnvironment,includeWindows:Boolean=true)=when(desktop) {
        DesktopEnvironment.PLASMA -> 4
        DesktopEnvironment.CUTEFISH -> if(includeWindows) 6 else 3
        else -> baseFreeGiB
    }
    fun driverAsset(choice:String):String {
        require(choice=="adreno" || choice=="xclipse")
        return if(musl) "guest/$choice.so" else "guest/glibc/$choice.so"
    }
    val waylandClient get()=when(this) {
        ALPINE -> "guest/luminux-wl"
        DEBIAN -> "guest/glibc/luminux-wl"
        UBUNTU -> null
    }
    fun waylandAvailable(desktop:DesktopEnvironment)=waylandClient!=null &&
        (desktop==DesktopEnvironment.LXQT || desktop==DesktopEnvironment.CUTEFISH && this==DEBIAN)
    fun scriptHeader(desktop:DesktopEnvironment)="profile=$token\nenvironment=${desktop.token}\n"
}

internal val Installed.catalogProfile:DesktopProfile?
    get()=images.firstOrNull { it.sha==digest }?.profile

internal fun Installed.desktopProfile(selection:DesktopProfile?):DesktopProfile? =
    catalogProfile ?: selection?.takeUnless { it==DesktopProfile.ALPINE }

internal fun Task.label(desktop:DesktopEnvironment)=when(this) {
    Task.DESKTOP -> "Start ${desktop.label}"
    Task.SETUP -> "Install ${desktop.label}"
    else -> title
}

enum class Resolution(val width:Int,val height:Int) {
    HD(1280,720), HD_PLUS(1600,900), FULL_HD(1920,1080);
    val standard get()=DesktopSize(width,height)
}

data class DesktopSize(val width:Int,val height:Int) {
    init {
        require(height==720 || height==900 || height==1080)
        require(width==height*16/9)
    }
    val geometry get()="${width}x$height"
}

data class LaunchOptions(val mode:Mode,val resolution:DesktopSize=Resolution.HD.standard,
                         val audio:Boolean=true,val gpu:Boolean=false,val zink:Boolean=true,
                         val refresh:Int=60,val wayland:Boolean=false,val direct:Boolean=false,
                         val vulkanCompositor:Boolean=false,
                         val environment:DesktopEnvironment=DesktopEnvironment.LXQT,
                         val importProfile:DesktopProfile?=null,
                         val nativeCutefish:Boolean=false,val cutefishDirect:Boolean=true,
                         val includeReef:Boolean=true,val includeWindows:Boolean=true,
                         val darlingProot:Boolean=false,val nativeApt:Boolean=false,
                         val cutefishServices:Boolean=false)

internal fun cutefishServicesKey(id:String,mode:Mode)="cutefishServices-${mode.name}-$id"
internal fun nativeCutefishKey(id:String)="nativeCutefish-$id"
internal fun cutefishDirectKey(id:String)="cutefishDirect-$id"
internal fun darlingProotKey(id:String)="darlingProot-$id"

internal fun Installed.canSelectDarlingProot(mode:Mode,environment:DesktopEnvironment) =
    mode==Mode.PROOT && environment==DesktopEnvironment.CUTEFISH && catalogProfile==DesktopProfile.DEBIAN

// Older bundles can still start. Only the current catalog supports both launchers.
internal fun Installed.hasCutefishStore():Boolean {
    val bundle=File(folder,"rootfs/opt/luminux-cutefish/current")
    return listOf("usr/bin/luminux-store","store/debian.sqlite3","usr/bin/luminux-chromium","usr/bin/luminux-browser").all {
        Files.isRegularFile(File(bundle,it).toPath(),NOFOLLOW_LINKS)
    }
}

enum class RenderNode(val token:String) {
    FIRST("128"), SECOND("129"), KGSL("kgsl");
    val path get()=if(this==KGSL) "/dev/kgsl-3d0" else "/dev/dri/renderD$token"
}

internal fun chooseNode(enabled:Boolean, accessible:(RenderNode)->Boolean):RenderNode? =
    if(enabled) listOf(RenderNode.FIRST,RenderNode.SECOND).firstOrNull(accessible) else null

// Lazily loaded only for an opted-in guest. The same version query as RADV
// distinguishes an openable display-only DRM device from the GPU render node.
internal object RenderProbe {
    init { System.loadLibrary("luminux-wayland") }
    private external fun amd(minor:Int):Int
    fun check(node:RenderNode):Boolean? = when(amd(node.token.toInt())) {
        1 -> true
        0 -> false
        else -> null
    }
}

internal fun guestDevice(enabled:Boolean,family:Family?,amdgpu:(RenderNode)->Boolean?={ null },
                         accessible:(RenderNode)->Boolean):RenderNode? {
    if(!enabled) return null
    if(family!=Family.XCLIPSE && accessible(RenderNode.KGSL)) return RenderNode.KGSL
    var unconfirmed:RenderNode?=null
    for(node in listOf(RenderNode.FIRST,RenderNode.SECOND)) {
        if(!accessible(node)) continue
        when(amdgpu(node)) {
            true -> return node
            false -> if(family!=Family.XCLIPSE && unconfirmed==null) unconfirmed=node
            null -> if(unconfirmed==null) unconfirmed=node
        }
    }
    return unconfirmed
}

internal fun guestIcd(node:RenderNode?,family:Family?):String = when {
    node==null -> "none"
    node==RenderNode.KGSL -> "adreno"
    family==Family.XCLIPSE -> "xclipse"
    else -> "none"
}

private fun stageIcd(context:Context,dir:File,choice:String,profile:DesktopProfile) {
    val library=File(dir,"guest-vk.so")
    val config=File(dir,"guest-vk.json")
    try {
        context.assets.open(profile.driverAsset(choice)).use { input ->
            library.outputStream().use { input.copyTo(it) }
        }
        check(library.setReadOnly())
        config.writeText("""{"file_format_version":"1.0.0","ICD":{"library_path":"/tmp/guest-vk.so","api_version":"1.4.0"}}""")
    } catch(_:Exception) {
        config.delete()
        library.delete()
    }
}

internal fun openable(node:RenderNode):Boolean = runCatching {
    val fd=android.system.Os.open(node.path, android.system.OsConstants.O_RDWR or
        closeOnExecFlag or android.system.OsConstants.O_NOFOLLOW or
        android.system.OsConstants.O_NONBLOCK,0)
    try { android.system.OsConstants.S_ISCHR(android.system.Os.fstat(fd).st_mode) }
    finally { android.system.Os.close(fd) }
}.getOrDefault(false)


internal fun runtimeFor(item:Installed,task:Task,choice:Mode?):Mode {
    if(task==Task.SHELL) return item.mode
    if(task!=Task.DESKTOP) return Mode.PROOT
    val mode=choice ?: item.mode
    require(mode!=Mode.CHROOT || item.mode==Mode.CHROOT) { "Rootless installations cannot request chroot." }
    return mode
}

data class Command(val args:List<String>,val env:List<String>,val screen:File? = null,
                   val mode:Mode=Mode.PROOT,val resolution:DesktopSize=Resolution.HD.standard,
                   val lease:FileOutputStream?=null,val audio:Boolean=false,val gpu:Boolean=false,
                   val downloads:AlpineMirror?=null,val gpuPath:String?=null,val refresh:Int=60,val wayland:Boolean=false,val direct:Boolean=false,
                   val environment:DesktopEnvironment=DesktopEnvironment.LXQT,val aptStage:File?=null,
                   val profile:DesktopProfile?=null,val nativeCutefish:Boolean=false,val zink:Boolean=true,
                   val portableRoot:File?=null,val applyPackages:Command?=null)

internal fun mappedAccount(passwd:String,uid:Int):String {
    require(uid%100000 >= 10000)
    val entries=passwd.lineSequence().filter { it.isNotBlank() && !it.startsWith("luminux:") }.toList()
    require(entries.none { it.split(':').getOrNull(2)==uid.toString() }) { "Guest UID is already in use. Choose PRoot." }
    return (entries+"luminux:x:$uid:$uid:Luminux:/home/luminux:/bin/sh").joinToString("\n",postfix="\n")
}

private fun sessionAccount(root:File,uid:Int):String {
    val passwd=File(root,"etc/passwd").toPath()
    check(Files.isDirectory(File(root,"etc").toPath(),NOFOLLOW_LINKS) &&
        Files.isRegularFile(passwd,NOFOLLOW_LINKS) && Files.size(passwd)<1024*1024-128) {
        "Invalid guest account file. Choose PRoot."
    }
    return mappedAccount(passwd.toFile().readText(),uid)
}

internal fun holdSession(dir:File):FileOutputStream {
    val handle=FileOutputStream(File(dir,"lease"))
    try {
        check(handle.channel.tryLock(0L,1L,false)!=null) { "Session is already in use." }
        return handle
    } catch(e:Exception) {
        handle.close()
        throw e
    }
}

internal fun packages(alpine:Boolean, names:String):String {
    val list=names.trim().split(Regex("\\s+"))
    require(list.size in 1..20 && list.all { it.matches(Regex("[a-z0-9][a-z0-9.+_-]{0,79}")) }) {
        "Use space-separated package names without options."
    }
    return (if(alpine) "apk add " else "install_apt ") + list.joinToString(" ")
}

internal fun prepareHome(root:File) {
    var current=root.toPath()
    for(part in listOf("home","luminux")) {
        current=current.resolve(part)
        if (!Files.exists(current,NOFOLLOW_LINKS)) Files.createDirectory(current)
        check(Files.isDirectory(current,NOFOLLOW_LINKS)) { "Guest home must be a real directory." }
    }
}

// Keep the transfer inbox in ~/Android independent of the live share.
// Only use an empty mount point in the guest. Never follow a guest link
// or hide an existing folder's contents behind the phone's files.
internal fun androidMountPoint(root:File):Boolean = runCatching {
    val mnt=root.toPath().resolve("mnt")
    if(!Files.isDirectory(mnt,NOFOLLOW_LINKS)) return false
    val target=mnt.resolve("Android")
    if(!Files.exists(target,NOFOLLOW_LINKS)) {
        Files.createDirectory(target,PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------")))
    }
    Files.isDirectory(target,NOFOLLOW_LINKS) && Files.newDirectoryStream(target).use { !it.iterator().hasNext() }
}.getOrDefault(false)

internal fun androidFilesBind(source:File,uid:Int):List<String> {
    require(source.path=="/storage/emulated/${uid/100000}")
    // PRoot's ! suffix suppresses dereferencing a final guest symlink.
    return listOf("-b","${source.path}:/mnt/Android!")
}

// The name is a separate argument to sh, never part of the script.
internal const val storePackageScript="live_store \"\$1\""

internal fun Installed.canUseNativeApt(task:Task,op:String?=null):Boolean {
    if(mode!=Mode.CHROOT) return false
    if(task==Task.REFRESH) return op==null && catalogProfile in setOf(DesktopProfile.DEBIAN,DesktopProfile.UBUNTU)
    if(task!=Task.INSTALL || catalogProfile!=DesktopProfile.DEBIAN || op==null) return false
    return op=="check" || (op.startsWith("install-") && validStoreOperation(op) &&
        !op.startsWith(ARTCRAFT_INSTALL) && !op.startsWith(DEB_FILE_INSTALL) &&
        op !in setOf("install-brave-browser","install-luminux-kvm","install-luminux-coding-deps",
            "install-cutefish-reef","install-hangover-wine"))
}

internal fun plan(context:Context,item:Installed,task:Task,names:String,options:LaunchOptions?=null,
                  storeOp:String?=null,homeTicket:java.util.UUID?=null):Command {
    val mode=runtimeFor(item,task,options?.mode)
    val nativeApt=options?.nativeApt==true
    if(nativeApt) require(options?.mode==Mode.CHROOT && homeTicket==null && item.canUseNativeApt(task,storeOp)) {
        "Choose an approved package operation for native chroot."
    }
    val resolution=options?.resolution ?: Resolution.HD.standard
    val root=File(item.folder,"rootfs")
    val libs=File(context.applicationInfo.nativeLibraryDir)
    val manager=GuestRuntime(libs,context.cacheDir)
    val shell=task==Task.SHELL
    val desktop=task==Task.DESKTOP
    val environment=options?.environment ?: DesktopEnvironment.LXQT
    val profile=item.desktopProfile(options?.importProfile)
    if(desktop || task==Task.SETUP) {
        requireNotNull(profile) { "Choose a compatible desktop profile first." }
        require(environment in profile.environments) { "Choose a supported desktop for this system." }
    } else if(!shell) require(item.catalogProfile!=null) { "Use the terminal for this custom image." }
    val alpine=profile==DesktopProfile.ALPINE
    val audio=desktop && options?.audio!=false
    val refresh=options?.refresh?.takeIf { it in 1..500 } ?: 60
    val cutefish=environment==DesktopEnvironment.CUTEFISH
    if(storeOp!=null) require(task==Task.INSTALL && cutefish && names.isEmpty() &&
        item.catalogProfile==DesktopProfile.DEBIAN && validStoreOperation(storeOp)) {
        "Choose a valid operation in the Cutefish App Store."
    }
    if(cutefish && (desktop || task==Task.SETUP)) {
        require(android.os.Build.VERSION.SDK_INT>=30) { "Cutefish requires Android 11 or later for Wayland." }
    }
    val wayland=desktop && (cutefish || options?.wayland==true)
    val nativeCutefish=options?.nativeCutefish==true
    val cutefishDirect=nativeCutefish && options?.cutefishDirect==true
    val zink=options?.zink!=false
    if(nativeCutefish) {
        require(wayland && cutefish && profile==DesktopProfile.DEBIAN) {
            "The native shell requires Cutefish preview on Debian 13 Wayland."
        }
        val assets=File(root,"opt/luminux-cutefish/current/usr/share/cutefish-compositor/shell")
        check(Files.isDirectory(assets.toPath(),NOFOLLOW_LINKS) &&
            Files.isRegularFile(File(assets,"application-missing.svg").toPath(),NOFOLLOW_LINKS)) {
            "Run Install Cutefish preview again to add the native shell, or turn it off to use the LXQt panel."
        }
    }
    val direct=desktop && options?.direct==true
    require(!wayland || profile?.waylandAvailable(environment)==true) { "Use X11 for this desktop." }
    val vulkanComposition=wayland && alpine && options?.vulkanCompositor==true
    // Only a confirmed desktop launch may request a GPU node, never setup or a shell.
    val gpu=desktop && options?.gpu==true
    val family=if(gpu) hardwareFamily(rendererName()) else null
    var guestFamily=family
    val node=guestDevice(gpu,family,{ candidate ->
        runCatching { RenderProbe.check(candidate) }.getOrNull().also {
            if(it==true) guestFamily=Family.XCLIPSE
        }
    },::openable)
    val icd=guestIcd(node,guestFamily)
    val gpuPath=when {
        !gpu -> "Software selected"
        node==null -> "No accessible compatible GPU device"
        node==RenderNode.KGSL -> "Adreno · KGSL"
        else -> (guestFamily?.title ?: "Unknown GPU")+" · renderD"+node.token
    }
    val storage=homeSelection(context,item)
    val liveHome=storage.live || storage.legacy
    if(shell || desktop) check(!liveHome || (mode==Mode.CHROOT && homeTicket!=null)) { LIVE_REQUIRES_ROOT }
    val portable=if(shell || desktop) portableSession(context,item) else null
    val mediaBinds=when {
        portable==null -> emptyList()
        isPortable(storage.token) -> retryHomeOpen { portable.binds() }
        else -> portable.binds()
    }
    prepareHome(root)
    refreshGuestDns(context,item)
    if(shell && item.mode==Mode.CHROOT) {
        val path=System.getenv("PATH") ?: "/system/bin:/system/xbin"
        return Command(manager.chroot(root,"shell",home=homeTicket),listOf("PATH=$path","TERM=xterm-256color"),mode=mode)
    }
    val cutefishStore=desktop && cutefish && item.hasCutefishStore()
    val services=cutefishStore && item.catalogProfile==DesktopProfile.DEBIAN && options?.cutefishServices==true
    val kvm=services && mode==Mode.CHROOT
    // Darling checks kernel-supplied sender credentials. Select the alternate
    // PRoot and matching app UID together, only for an opted-in desktop.
    // An unavailable account mapping leaves the ordinary launcher intact.
    val uid=android.os.Process.myUid()
    val phone=if(services) androidFilesRoot(context,item) else null
    // PRoot can warn and continue if a bind disappears during startup.
    // Pass only the numeric identity to the guest for a positive check.
    val phoneIdentity=if(phone!=null && mode==Mode.PROOT) runCatching {
        android.system.Os.stat(phone.path).let { "${it.st_dev}:${it.st_ino.toULong()}" }
    }.getOrNull() else null
    val sharedFiles=phone?.takeIf { (mode==Mode.CHROOT || phoneIdentity!=null) && androidMountPoint(root) }
    val prootAccount=if(cutefishStore && options?.darlingProot==true && item.canSelectDarlingProot(mode,environment))
        runCatching { sessionAccount(root,uid) }.getOrNull() else null
    fun script(name:String)=context.assets.open("$name.sh").bufferedReader().use {it.readText()}
    val command=when(task) {
        Task.SHELL -> null
        Task.REFRESH -> when {
            alpine -> "apk update"
            cutefish && item.catalogProfile==DesktopProfile.DEBIAN -> """
                refresh_apt
                if [ -x /opt/luminux-cutefish/current/usr/bin/luminux-store ]; then
                    /opt/luminux-cutefish/current/usr/bin/luminux-store --refresh-index ||
                        echo "Package lists updated. Run Install Cutefish preview again to update the App Store catalog." >&2
                fi
            """.trimIndent()
            else -> "refresh_apt"
        }
        Task.INSTALL -> if(storeOp!=null) storePackageScript else packages(alpine,names)
        Task.SETUP -> {
            val target=checkNotNull(profile)
            val windows=cutefish && options?.includeWindows!=false
            val freeGiB=target.freeGiB(environment,windows)
            val needed=freeGiB*1024*MIB
            if(root.usableSpace<=needed) StorageCache(context,item).prepare(needed)
            check(root.usableSpace>needed) {
                "Free at least $freeGiB GiB before installing ${environment.label}."+
                    if(windows) " You can also turn off Windows Apps and install it later." else ""
            }
            target.scriptHeader(environment)+
                (if(cutefish) "include_reef=${if(options?.includeReef==false) "off" else "on"}\n"+
                    "include_windows=${if(windows) "on" else "off"}\n" else "")+
                script("provision")
        }
        Task.DESKTOP -> {
            val target=checkNotNull(profile)
            val hint="Run ${Task.SETUP.label(environment)} first."
            check(File(root,"usr/bin/${environment.panel}").isFile) { hint }
            if(environment==DesktopEnvironment.LXQT) {
                check(listOf("pcmanfm-qt","qterminal").all { File(root,"usr/bin/$it").isFile }) { hint }
                if(!wayland) check(File(root,"usr/bin/openbox").isFile) { hint }
            }
            if(cutefish) check(listOf("filemanager","terminal","calculator","text-editor").all {
                File(root,"opt/luminux-cutefish/current/usr/bin/cutefish-$it").isFile
            }) { hint }
            if(wayland) {
                require(android.os.Build.VERSION.SDK_INT>=30) { "Wayland requires Android 11 or later." }
                check(listOf("labwc","wlr-randr").all { File(root,"usr/bin/$it").isFile }) {
                    "Run ${Task.SETUP.label(environment)} once to add Wayland support. Your files are preserved."
                }
            } else check(File(root,"usr/bin/${target.server}").isFile) { hint }
            val catalog=if(cutefish) "export LUMINUX_CATALOG_INSTALL=${if(services) 1 else 0}\n" else ""
            val darling=if(mode==Mode.PROOT) "export LUMINUX_DARLING_PROOT=${if(prootAccount!=null) 1 else 0}\n" else ""
            val worker=if(kvm) "export LUMINUX_KVM=1\n" else ""
            target.scriptHeader(environment)+catalog+darling+worker+"native_cutefish=${if(nativeCutefish) "on" else "off"}\n"+
                "android_files=${if(sharedFiles!=null) "on" else "off"}\n"+
                "android_identity=${phoneIdentity.orEmpty()}\n"+
                "cutefish_direct=${if(cutefishDirect) "on" else "off"}\n"+
                "wayland=${if(wayland) "on" else "off"}\nvk_compositor=${if(vulkanComposition && gpu) "on" else "off"}\ngeometry=${resolution.geometry}\nrefresh=$refresh\nzink=${if(zink) "on" else "off"}\nvk_choice=$icd\naudio=${if(audio) "on" else "off"}\ngpu=${if(gpu) "auto" else "off"}\n"+script("desktop")
        }
    }
    val id=UUID.randomUUID()
    val tmp=if(desktop) File(context.filesDir,"display-$id").also {
        check(File(it,"screen").path.toByteArray().size < 108) { "Display path is too long." }
        Files.createDirectory(it.toPath(),PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------")))
    } else null
    if(tmp!=null) {
        // These APK resources are shared by all desktop profiles. Only the
        // session-private copies are visible to guest code, never another Home.
        try {
            for(name in listOf("darwin_bundle.py","darwin_runtime.py","darwin_install.py","darwin_setup.py")) {
                val file=File(tmp,name)
                val bytes=context.assets.open(name).use { Files.copy(it,file.toPath()) }
                check(bytes>0 && file.setReadOnly()) { "Could not stage Mac application tools." }
            }
            if(cutefishStore) {
                val contents=File(tmp,"ReefFixture.app/Contents")
                check(File(contents,"MacOS").mkdirs())
                for(name in listOf("Info.plist","MacOS/ReefFixture")) {
                    val file=File(contents,name)
                    val bytes=context.assets.open("guest/ReefFixture.app/Contents/$name").use { Files.copy(it,file.toPath()) }
                    check(bytes>0 && file.setReadOnly())
                    if(name.startsWith("MacOS/")) check(file.setExecutable(true,true))
                }
            }
        } catch(e:Exception) { removeTree(tmp); throw e }
    }
    if(tmp!=null && alpine) {
        val stack=File(tmp,"luminux-stack.so")
        runCatching {
            context.assets.open("guest/luminux-stack.so").use { input ->
                stack.outputStream().use { input.copyTo(it) }
            }
            check(stack.setReadOnly())
        }.onFailure { stack.delete() }
    }
    if(gpu && tmp!=null) {
        if(icd!="none") stageIcd(context,tmp,icd,checkNotNull(profile))
    }
    if(tmp!=null && wayland) {
        try {
            if(icd=="xclipse" && vulkanComposition) {
                val drm=File(tmp,"compositor").also { check(it.mkdir()) }
                val library=File(drm,"libdrm.so.2")
                context.assets.open("guest/libdrm.so.2").use { input ->
                    library.outputStream().use { input.copyTo(it) }
                }
                check(library.setReadOnly())
            }
            fun stageExecutable(asset:String,name:String) {
                val file=File(tmp,name)
                context.assets.open(asset).use { source ->
                    file.outputStream().use { source.copyTo(it) }
                }
                check(file.length()>0L && file.setExecutable(true,true)) { "Could not prepare $name." }
            }
            stageExecutable(checkNotNull(profile?.waylandClient),"luminux-wl")
            if(nativeCutefish) {
                stageExecutable("guest/glibc/cutefish-compositor","cutefish-compositor")
                for(module in listOf("luminux-menu-gtk3.so","luminux-menu-qt5.so","luminux-menu-qt6.so","luminux-audacity-ipc.so","reaper_luminux.so","libEGL_luminux.so.0","libgallium-luminux.so","luminux-client-vk","luminux-client-gl")) {
                    stageExecutable("guest/glibc/$module",module)
                    check(File(tmp,module).setReadOnly())
                }
                for(asset in listOf("menu_integration.py","electron_controls.py")) {
                    stageExecutable(asset,asset)
                    check(File(tmp,asset).setReadOnly())
                }
            }
            // Update clients on every session, even on installations that
            // predate the App Store or still contain the nightly executables.
            if(cutefish) {
                for(client in listOf("cutefish-filemanager","cutefish-settings","cutefish-system-monitor")) {
                    stageExecutable("guest/glibc/$client",client)
                    check(File(tmp,client).setReadOnly())
                }
            }
            if(cutefishStore) {
                stageExecutable("cutefish-defaults.py","luminux-defaults")
                stageExecutable("cutefish-chromium.py","luminux-browser")
                stageExecutable("cutefish-store.py","luminux-store")
                stageExecutable("reaper_runtime.py","luminux-reaper-runtime")
                check(File(tmp,"luminux-reaper-runtime").setReadOnly())
                val braveIcon=File(tmp,"brave.svg")
                val bytes=context.assets.open("brave.svg").use { Files.copy(it,braveIcon.toPath()) }
                check(bytes>0 && braveIcon.setReadOnly()) { "Could not stage the Brave icon." }
                stageExecutable("cutefish-reef.py","luminux-reef")
                stageExecutable("cutefish-windows.py","luminux-windows")
                if(kvm) for(asset in listOf("kvm_session.py","kvm_resources.py","kvm_t3.py","kvm_viewer.py","kvm_payload.py","kvm_bench.py","kvm_graphics.py",
                    "kvm_workspace.py","native_fex.py","kvm_fex.py")) {
                    stageExecutable(asset,asset)
                    check(File(tmp,asset).setReadOnly())
                }
                for(asset in listOf("reaper_store.py","artcraft.py","artcraft_launch.py","artcraft_delivery.py","deb_installer.py","coding_tools.py","coding_sources.py",
                    "coding_t3.py","coding_firefox.py","coding_desktop.py","coding_chat.py")) {
                    stageExecutable(asset,asset)
                    check(File(tmp,asset).setReadOnly())
                }
                for(folder in listOf("coding-icons","artcraft-icons")) {
                    val icons=File(tmp,folder)
                    check(icons.mkdir())
                    for(name in checkNotNull(context.assets.list(folder))) {
                        val file=File(icons,name)
                        val length=context.assets.open("$folder/$name").use { Files.copy(it,file.toPath()) }
                        check(length>0 && file.setReadOnly())
                    }
                }
                // T3 may have no system boot ID in a process-only chroot
                // or under Android's procfs restrictions in PRoot.
                File(tmp,"luminux-session-id").apply {
                    writeText("$id\n")
                    check(setReadOnly())
                }
                check(File(tmp,"coding-runtime").mkdir())
                stageExecutable("guest/coding-identity.so","coding-runtime/coding-identity.so")
                check(File(tmp,"coding-runtime/coding-identity.so").setReadOnly())
                if(kvm) {
                    stageExecutable("guest/kvm-device.so","coding-runtime/kvm-device.so")
                    check(File(tmp,"coding-runtime/kvm-device.so").setReadOnly())
                }
            }
            File(tmp,"desktop.sh").writeText(checkNotNull(command))
        } catch(e:Exception) { removeTree(tmp); throw e }
    } else if(tmp!=null && alpine) {
        val server=File(tmp,"Xvnc")
        runCatching {
            context.assets.open("guest/Xvnc").use { source ->
                server.outputStream().use { target -> source.copyTo(target) }
            }
            check(server.setExecutable(true,true))
        }.onFailure { server.delete() }
    }
    if(audio && tmp!=null) {
        try { File(tmp,"test.wav").writeBytes(stereoChime()) }
        catch(e:Exception) { removeTree(tmp); throw e }
    }
    if(desktop && mode==Mode.CHROOT) {
        val dir=checkNotNull(tmp)
        try {
            val path=System.getenv("PATH") ?: "/system/bin:/system/xbin"
            File(dir,"passwd").writeText(sessionAccount(root,uid))
            if(!wayland) File(dir,"desktop.sh").writeText(checkNotNull(command))
            val action=if(cutefish && profile==DesktopProfile.DEBIAN) "desktop-browser" else "desktop"
            return Command(manager.chroot(root,action,id,node,homeTicket,androidFiles=sharedFiles!=null), listOf("PATH=$path","TERM=xterm-256color"),
                dir,mode,resolution,holdSession(dir),audio,gpu,gpuPath=gpuPath,refresh=refresh,wayland=wayland,direct=direct,
                environment=environment,profile=profile,nativeCutefish=nativeCutefish,zink=zink)
        } catch(e:Exception) {
            removeTree(dir)
            throw e
        }
    }
    val proot=if(prootAccount==null) "libproot" else "libproot-darwin"
    val argv=mutableListOf(File(libs,"$proot.so").path,"--kill-on-exit","-r",root.path,"-w",if(shell) "/home/luminux" else "/")
    argv.addAll(mediaBinds)
    if(!shell && !desktop) argv.add("-0")
    if(desktop) {
        val dir=checkNotNull(tmp)
        val identity=if(prootAccount==null) "1000:1000" else "$uid:$uid"
        argv.addAll(listOf("-i",identity,"-b","${dir.path}:/tmp"))
        if(sharedFiles!=null) argv.addAll(androidFilesBind(sharedFiles,uid))
        if(prootAccount!=null) {
            val passwd=File(dir,"passwd")
            try {
                passwd.writeText(prootAccount)
                check(passwd.setReadOnly())
            } catch(e:Exception) { removeTree(dir); throw e }
            argv.addAll(listOf("-b","${passwd.path}:/etc/passwd"))
        }
        // Give both X11 and Wayland applications /dev/shm. Share only
        // this session's private directory, matching chroot's private tmpfs.
        val shm=File(checkNotNull(tmp),"shm")
        if(!shm.mkdir()) { removeTree(tmp); error("Could not prepare desktop shared memory.") }
        argv.addAll(listOf("-b","${shm.path}:/dev/shm"))
    }
    if(node!=null) argv.addAll(listOf("-b",node.path))
    for(path in listOf("/proc","/dev/null","/dev/zero","/dev/random","/dev/urandom","/dev/ptmx","/dev/pts")) {
        if(File(path).exists()) argv.addAll(listOf("-b",path))
    }
    val packageTask=task==Task.SETUP || task==Task.REFRESH || task==Task.INSTALL
    // Package scripts always use simulated root. Keep Home out of both
    // stages of native downloads, including when a desktop is live.
    fun packageHome(dir:File) {
        if(nativeApt || liveHome || isPortable(storage.token)) {
            val isolated=File(dir,"package-home")
            check(isolated.mkdir())
            argv.addAll(listOf("-b",isolated.path+":/home/luminux"))
        }
    }
    val useMirror=alpine && packageTask
    val useApt=!alpine && packageTask
    val run=when {
        useMirror -> script("alpine")+"\n"+checkNotNull(command)
        useApt -> script("apt")+"\n"+checkNotNull(command)
        else -> command
    }
    if(useApt || useMirror) PackageStaging.recover(context.cacheDir)
    val aptStage=if(useApt) {
        val dir=if(nativeApt) Files.createDirectory(context.cacheDir.toPath().resolve("apt-$id"),
            PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------"))).toFile()
            else Files.createTempDirectory(context.cacheDir.toPath(),"apt-").toFile()
        try {
            // Write new files in the private staging directory before sharing
            // it with PRoot. Never open a guest destination for writing.
            fun stageAsset(path:String) {
                val target=File(dir,path.substringAfterLast('/'))
                val bytes=context.assets.open(path).use { Files.copy(it,target.toPath()) }
                check(bytes>0 && target.setReadOnly()) { "Could not prepare ${target.name}." }
            }
            if(storeOp!=null) stageAsset("cutefish-store.py")
            if(storeOp!=null && (!storeOp.startsWith("install-") || storeOp.startsWith(ARTCRAFT_INSTALL)))
                stageAsset("artcraft.py")
            if(storeOp?.startsWith(DEB_FILE_INSTALL)==true) stageAsset("deb_installer.py")
            if(storeOp=="install-luminux-coding-deps") stageAsset("guest/bwrap")
            if(storeOp=="install-luminux-kvm") {
                stageAsset("kvm_image.py")
                stageAsset("kvm_init.sh")
                stageAsset("kvm_agent.py")
                stageAsset("kvm_t3.py")
                stageAsset("coding_chat.py")
                for(file in listOf("kvm_system.sh","kvm_services.sh","kvm_graphics.sh",
                    "kvm_graphics.py","kvm_bench.py","kvm_fex.sh","kvm_fex.py","kvm_apps.py")) stageAsset(file)
            }
            if(task==Task.SETUP && cutefish) {
                stageAsset("cutefish-store.py")
                stageAsset("brave.svg")
                stageAsset("COPYING-WhiteSur.txt")
                stageAsset("cutefish-chromium.py")
                stageAsset("guest/glibc/cutefish-settings")
                stageAsset("guest/glibc/cutefish-filemanager")
                stageAsset("guest/glibc/cutefish-system-monitor")
            }
            // Test on app storage, before calling any package scripts. Use
            // ordinary dpkg whenever the filesystem permits hard links.
            if(task!=Task.REFRESH && storeOp!="check" && !canLink(dir)) stageAsset("guest/luminux-apt.so")
            argv.addAll(listOf("-b","${dir.path}:/tmp"))
            packageHome(dir)
            dir
        } catch(e:Exception) {
            removeTree(dir)
            throw e
        }
    } else null
    val mirror=if(useMirror) {
        val dir=Files.createTempDirectory(context.cacheDir.toPath(),"alpine-").toFile()
        try {
            argv.addAll(listOf("-b","${dir.path}:/tmp"))
            packageHome(dir)
            AlpineMirror(dir,StorageCache(context,item))
        } catch(e:Exception) {
            removeTree(dir)
            throw e
        }
    } else null
    val launch=when {
        nativeApt -> "luminux_phase=apply\n"+checkNotNull(run)
        mediaBinds.isEmpty() -> run
        else -> portableStart(run)
    }
    argv.addAll(if(launch==null) listOf("/bin/sh","-i") else listOf("/bin/sh","-ec",launch))
    if(storeOp!=null) argv.addAll(listOf("luminux-store",storeOp))
    val regular=Command(argv,listOf("PROOT_LOADER=${libs.path}/$proot-loader.so",
        "PROOT_TMP_DIR=${context.cacheDir.path}","HOME=/home/luminux","TERM=xterm-256color",
        "LANG=C.UTF-8","SHELL=/bin/sh","PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),tmp,mode,resolution,audio=audio,gpu=gpu,downloads=mirror,gpuPath=gpuPath,refresh=refresh,wayland=wayland,direct=direct,
        environment=environment,aptStage=aptStage,profile=profile,nativeCutefish=nativeCutefish,zink=zink,
        portableRoot=portable?.activeRoot?.toFile())
    if(!nativeApt) return regular
    val dir=checkNotNull(aptStage)
    try {
        val install=storeOp!=null && storeOp!="check"
        val prefix=buildString {
            append("set -eu\n[ \"$(id -u)\" != 0 ] || exit 125\n")
            if(storeOp!=null) {
                // The package name is always data. The root manager sees
                // only the helper, fixed action, installation path and UUID.
                Files.write(dir.toPath().resolve("apt-operation"),storeOp.toByteArray(),CREATE_NEW)
                append("set -- \"$(cat /tmp/apt-operation)\"\n")
            }
            if(install) append("luminux_phase=prepare\nLUMINUX_APT_CACHE=1\n")
        }
        Files.write(dir.toPath().resolve("passwd"),sessionAccount(root,uid).toByteArray(),CREATE_NEW)
        Files.write(dir.toPath().resolve("apt-prepare.sh"),(prefix+checkNotNull(run)).toByteArray(),CREATE_NEW)
        val path=System.getenv("PATH") ?: "/system/bin:/system/xbin"
        return Command(manager.chroot(root,"apt",id),listOf("PATH=$path","TERM=xterm-256color"),
            mode=Mode.CHROOT,environment=environment,profile=profile,aptStage=dir,lease=holdSession(dir),
            applyPackages=if(install) regular else null)
    } catch(e:Exception) { removeTree(dir); throw e }
}


private fun canLink(directory:File):Boolean {
    val source=Files.createTempFile(directory.toPath(),"source-",".tmp")
    val alias=directory.toPath().resolve("alias")
    return try {
        Files.createLink(alias,source)
        true
    } catch(_:java.io.IOException) {
        false
    } catch(_:UnsupportedOperationException) {
        false
    } finally {
        Files.deleteIfExists(alias)
        Files.deleteIfExists(source)
    }
}
