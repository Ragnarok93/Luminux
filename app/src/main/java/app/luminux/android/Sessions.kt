package app.luminux.android

import android.app.*
import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.os.IBinder
import android.os.FileObserver
import android.os.Handler
import android.os.Looper
import android.view.*
import androidx.compose.runtime.*
import com.termux.terminal.*
import com.termux.view.*
import kotlinx.coroutines.*
import java.io.File

class SessionService : Service() {
    companion object { const val RESUME="app.luminux.android.RESUME" }
    override fun onBind(intent: Intent?): IBinder? = null
    override fun onStartCommand(intent: Intent?, flags: Int, id: Int): Int {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("linux","Linux sessions",NotificationManager.IMPORTANCE_LOW))
        val show=PendingIntent.getActivity(this,0,Intent(this,MainActivity::class.java)
            .setAction(RESUME)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),PendingIntent.FLAG_IMMUTABLE)
        startForeground(7,Notification.Builder(this,"linux")
            .setSmallIcon(R.drawable.ic_luminux).setContentTitle("Luminux session active")
            .setContentText("Open Luminux to resume or stop Linux.").setContentIntent(show)
            .setOngoing(true).build())
        if (Sessions.live.values.none { it.exit==null }) stopSelf()
        return START_NOT_STICKY
    }
    override fun onDestroy() {
        Sessions.live.values.filter { it.exit==null }.forEach { it.stop() }
        super.onDestroy()
    }
}

object Sessions {
    val live=mutableStateMapOf<File,Console>()
    var visible by mutableStateOf<Console?>(null)
    var opening by mutableStateOf(false)
    internal var openingHome by mutableStateOf<String?>(null)
    var failure by mutableStateOf<String?>(null)
    internal val homeNotices=mutableStateListOf<HomeNotice>()
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.Main.immediate)
    fun resume() {
        fun Console.running()=exit==null && !ending
        if(visible?.running()==true) return
        val running=live.values.filter { it.running() }
        visible=running.firstOrNull { it.desktop!=null } ?: running.firstOrNull() ?: visible
    }
    fun open(context:Context,item:Installed,task:Task,names:String="",options:LaunchOptions?=null) {
        if(opening || item.folder in Homes.working) return
        live[item.folder]?.let { visible=it; return }
        val app=context.applicationContext
        opening=true
        scope.launch {
            try {
                withContext(Dispatchers.IO) { HomeStorage(app,item).recover() }
                val choice=homeSelection(app,item)
                val mode=runtimeFor(item,task,options?.mode)
                val interactive=task==Task.DESKTOP || task==Task.SHELL
                if(choice.legacy && item.mode==Mode.PROOT) error(LEGACY_PORTABLE)
                if(choice.legacy && !interactive) error("Start the chroot shell or desktop once to upgrade Home before managing packages.")
                if((choice.live || choice.legacy) && interactive) check(mode==Mode.CHROOT) { LIVE_REQUIRES_ROOT }
                if((choice.legacy || choice.live) && interactive) {
                    openingHome=if(choice.legacy && item.mode==Mode.CHROOT) "Upgrading Home on the selected drive…" else "Opening Home…"
                    withContext(Dispatchers.IO) {
                        var last=-1L
                        HomeStorage(app,item).start { count ->
                            if(count/MIB!=last) {
                                last=count/MIB
                                openingHome="Opening Home · $last MiB"
                            }
                        }
                    }
                    openingHome=null
                }
                if(interactive && (isPortable(choice.token) || choice.live))
                    openingHome="Connecting to Home…"
                val cmd=withContext(Dispatchers.IO) {
                    val ticket=MountedHomes.reserve(app,item,task,mode)
                    plan(app,item,task,names,options,homeTicket=ticket)
                }
                val console=try { Console(app,item,task,cmd,options) } catch(e:Exception) {
                    cmd.lease?.close()
                    cmd.aptStage?.let { withContext(Dispatchers.IO) { removeTree(it) } }
                    cmd.downloads?.let { withContext(Dispatchers.IO) { removeTree(it.directory()) } }
                    cmd.screen?.let { withContext(Dispatchers.IO) { removeTree(it) } }
                    throw e
                }
                live[item.folder]=console
                try {
                    app.startForegroundService(Intent(app,SessionService::class.java))
                    console.start()
                    visible=console
                } catch (e: Exception) {
                    live.remove(item.folder)
                    console.stop()
                    console.releaseDownloads()
                    if(cmd.screen!=null) withContext(Dispatchers.IO) { removeTree(cmd.screen) }
                    idle(app)
                    throw e
                }
            } catch(e: Exception) {
                withContext(Dispatchers.IO) { runCatching { MountedHomes.close(item) } }
                val homeProblem=when(e.message) {
                    LIVE_UNAVAILABLE -> HomeRelease.UNAVAILABLE
                    PORTABLE_UNAVAILABLE -> HomeRelease.PORTABLE
                    else -> null
                }
                if(homeProblem!=null && (task==Task.SHELL || task==Task.DESKTOP))
                    homeNotices.add(HomeNotice(item,task,options,homeProblem))
                else failure=if(e is IllegalArgumentException || e is IllegalStateException) e.message ?: "Invalid setup."
                    else "Could not start this session (${e.javaClass.simpleName}). Check the installation."
            } finally { openingHome=null; opening=false }
        }
    }
    fun idle(context:Context) {
        if(live.values.none { it.exit==null }) context.stopService(Intent(context,SessionService::class.java))
    }
}

// Cutefish confirms logout in its own compositor or compatibility panel.
// Keep the terminal available for failures and all other tasks.
internal fun isCutefishLogout(task:Task,environment:DesktopEnvironment,status:Int)=
    task==Task.DESKTOP && environment==DesktopEnvironment.CUTEFISH && status==0

// Only the native Cutefish GPU launcher reserves these exit codes.
// Keep the session log available in either runtime after a failed check.
internal fun Command.cutefishGpuFailure(status:Int?):String? {
    if(!nativeCutefish || !gpu || !zink || environment!=DesktopEnvironment.CUTEFISH) return null
    val reason=when(status) {
        91 -> "Cutefish could not verify hardware Vulkan."
        92 -> "The Cutefish compositor could not draw a valid GPU frame."
        93 -> "Cutefish could not select a hardware OpenGL renderer for apps."
        else -> return null
    }
    return "$reason Check the log below, then tap Done and start the desktop again."
}

class Console(private val app:Context,val item:Installed,val task:Task,private val cmd:Command,
              private val options:LaunchOptions?=null):
    TerminalSessionClient,TerminalViewClient {
    private val aptCache=cmd.aptStage?.takeIf {
        item.catalogProfile!=null && (task==Task.SETUP || task==Task.INSTALL)
    }?.let { dir -> runCatching { AptCache(app,dir,item) }.getOrNull() }
    private val session=TerminalSession(cmd.args.first(),app.filesDir.path,cmd.args.toTypedArray(),
        (if(aptCache!=null) cmd.env+"LUMINUX_APT_CACHE=1" else cmd.env).toTypedArray(),4000,this)
    var exit by mutableStateOf<Int?>(null)
    internal val graphicsFailure get()=cmd.cutefishGpuFailure(exit)
    var terminal:TerminalView?=null
    val title=task.label(cmd.environment)
    val mode=cmd.mode
    val driver=savedDriver(app,item)
    internal val media=cmd.screen?.let { DesktopMedia(app,it,cmd.audio,cmd.gpu,cmd.gpuPath,cmd.profile,cmd.environment,cmd.nativeCutefish,cmd.zink) }
    internal val exchangeDir get()=cmd.screen
    internal val dock=DockState(cmd.screen!=null &&
        app.getSharedPreferences("desktops",Context.MODE_PRIVATE).getString(DOCK_SYSTEM,null)==item.folder.name)
    val desktop=cmd.screen?.let {
        DesktopLink(File(it,"screen"),cmd.resolution,driver,cmd.refresh,cmd.wayland,cmd.direct,cmd.nativeCutefish)
    }
    var showDesktop by mutableStateOf(desktop!=null)
    internal var cutefishStalled by mutableStateOf(false)
    internal val desktopLock = DesktopLock()
    var confirmEnd by mutableStateOf(false)
    internal var bulkOpen by mutableStateOf(false)
    var ending by mutableStateOf(false)
        private set
    private var networkWatch:Job?=null
    private var watcher:FileObserver?=null
    private var transfer:Thread?=null
    private val homeChoice=if(task==Task.SHELL || task==Task.DESKTOP) homeSelection(app,item) else null
    private val portable=cmd.portableRoot?.let { portableSession(app,item) }
    internal val externalHome=homeChoice?.live==true || portable!=null
    private var driveLost=false
    private fun portablePresent()=cmd.portableRoot?.let { portable?.connected(it.toPath()) }==true
    private val homeWatch=if(!externalHome) null else HomeMediaWatch(app,homeChoice?.driveId(),{
        if(portable!=null) portablePresent() else MountedHomes.online(item)
    }) {
        if(exit==null && !ending && Sessions.live[item.folder]===this) {
            driveLost=true
            stop()
        }
    }

    internal val desktopServices=options?.cutefishServices==true && item.catalogProfile==DesktopProfile.DEBIAN &&
        task==Task.DESKTOP && cmd.environment==DesktopEnvironment.CUTEFISH && cmd.profile==DesktopProfile.DEBIAN
    internal val deviceAccess=DeviceAccess().apply {
        if(desktopServices) { allow(DeviceAction.UP); allow(DeviceAction.BRIGHTER) }
    }
    internal val kvm=cmd.screen?.takeIf {
        desktopServices && mode==Mode.CHROOT && item.mode==Mode.CHROOT && cmd.lease!=null
    }?.let { KvmWorker(app,item,it,checkNotNull(cmd.lease),cmd.gpu) }
    internal val cutefishInbox=cmd.screen?.takeIf {
        task==Task.DESKTOP && cmd.environment==DesktopEnvironment.CUTEFISH && cmd.profile==DesktopProfile.DEBIAN
    }?.let { CutefishInbox(it,desktopServices,kvm!=null) }
    private val monitor=cmd.screen?.takeIf { cutefishInbox!=null }?.let(::DesktopMonitor)
    internal val batteries=cmd.screen?.takeIf { cmd.nativeCutefish }?.let {
        DesktopBattery(app,it,item.folder.name)
    }
    internal val store=cmd.screen?.takeIf { desktopServices }
        ?.let { LiveStore(app,item,it,nativeDesktop=mode==Mode.CHROOT && cmd.lease!=null) }

    internal fun performStoreAction(request:CutefishRequest.PackageAction) {
        if(cutefishInbox?.pending!==request || Sessions.live[item.folder]!==this ||
            Sessions.visible!==this || exit!=null || ending || confirmEnd || !showDesktop) return
        // Only PRoot transactions may originate in a desktop. An Android
        // root permission request is never part of an App Store download.
        store?.let { queue ->
            if(!queue.busy) {
                queue.prompt(request.operation)
                queue.submit(request)
            }
        }
    }

    internal fun pauseRequests() {
        cutefishInbox?.clear()
        desktopLock.pause()
    }

    // Existing end-session requests only ask for a confirmation.
    internal fun desktopRequest(name:String?,ticket:Any?=null) {
        // Cutefish owns logout. Host lock, transfer and shutdown controls
        // are reachable only through a deliberate host toolbar action.
        if(cmd.environment==DesktopEnvironment.CUTEFISH || desktopLock.locked || desktopLock.pending) return
        if(name=="lock-desktop.request" && ticket!=null && Sessions.visible===this && showDesktop &&
            desktop?.ready==true && exit==null && !ending && !confirmEnd && !bulkOpen &&
            cutefishInbox?.pending==null) desktopLock.receive(ticket)
        // A Linux request may open the chooser only. The transfer direction
        // and file must always be selected by the user in Android.
        if(name=="bulk-files.request" && Sessions.visible===this && showDesktop &&
            desktop?.ready==true && exit==null && !ending && !confirmEnd && cutefishInbox?.pending==null)
            bulkOpen=true
        if(name=="end-session.request" && desktop!=null && exit==null && !ending)
            confirmEnd=true
    }

    @Suppress("DEPRECATION") // File constructor requires API 29.
    private fun watchDesktop(directory:File) {
        val main=Handler(Looper.getMainLooper())
        watcher=object:FileObserver(directory.path,FileObserver.CLOSE_WRITE or FileObserver.DELETE) {
            override fun onEvent(event:Int,path:String?) {
                // A stall notice is advisory. Never stop a session or launch
                // anything at the request of a guest file.
                if(path=="cutefish.stalled" && cmd.nativeCutefish) {
                    main.post {
                        if(!ending && exit==null) cutefishStalled=(event and FileObserver.CLOSE_WRITE)!=0
                    }
                    return
                }
                if((event and FileObserver.CLOSE_WRITE)==0) return
                if(path=="luminux-monitor.request") {
                    monitor?.request()
                    return
                }
                // Cutefish sends a close notification only. Never read guest
                // text, coordinates, filenames or commands for keyboard input.
                if(path=="cutefish-ime.request" && cmd.nativeCutefish) {
                    desktop?.textTap?.hint { action ->
                        main.post {
                            if(Sessions.visible===this@Console && showDesktop && exit==null && !desktopLock.locked &&
                                !ending && !confirmEnd && cutefishInbox?.pending==null) action.run()
                        }
                    }
                } else if(path=="lock-desktop.request" && cmd.environment!=DesktopEnvironment.CUTEFISH) {
                    val ticket=desktopLock.claim() ?: return
                    main.post { desktopRequest(path,ticket) }
                } else if(path=="end-session.request" || path=="bulk-files.request")
                    main.post { desktopRequest(path) }
                else if(path!=null && path.startsWith("luminux-") && path.endsWith(".request"))
                    cutefishInbox?.offer(path,main)
            }
        }.also { it.startWatching() }
    }
    private fun stopWatching() {
        networkWatch?.cancel()
        networkWatch=null
        monitor?.close()
        batteries?.close()
        desktop?.textTap?.cancel()
        pauseRequests()
        watcher?.stopWatching()
        watcher=null
    }
    fun releaseDownloads(success:Boolean=false) {
        cmd.aptStage?.let { dir ->
            CoroutineScope(Dispatchers.IO).launch {
                try { runCatching { aptCache?.finish(success) } }
                finally { runCatching { removeTree(dir) } }
            }
        }
        val mirror=cmd.downloads ?: return
        mirror.stop()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                transfer?.join()
                if(success) runCatching { mirror.remember() }
            } finally { runCatching { removeTree(mirror.directory()) } }
        }
    }
    fun start() {
        cmd.downloads?.let { transfer=kotlin.concurrent.thread(name="Alpine download") { it.run() } }
        // The guest uses ordinary APT if its cache observer is unavailable.
        runCatching { aptCache?.start() }
        if(mode==Mode.CHROOT && (task==Task.DESKTOP || task==Task.SHELL))
            networkWatch=watchGuestDns(app,item)
        cmd.screen?.let(::watchDesktop)
        batteries?.start()
        store?.start { desktop?.ready==true && !ending && exit==null }
        homeWatch?.start()
        session.updateSize(88,26,9,18)
        media?.start()
        desktop?.start()
    }
    fun stop() {
        if(exit!=null || ending) return
        confirmEnd=false
        ending=true
        homeWatch?.close()
        store?.stopScheduling()
        stopWatching()
        cmd.downloads?.stop()
        media?.stop()
        if(!driveLost && cmd.lease!=null && kvm?.running==true) {
            CoroutineScope(Dispatchers.Main.immediate).launch {
                try { kvm.stopBeforeDesktop() }
                finally {
                    cmd.lease.close()
                    if(exit==null) desktop?.stop()
                }
            }
            return
        }
        desktop?.stop()
        if(cmd.lease!=null) {
            cmd.lease.close()
            return
        }
        val pid=session.pid
        if(pid<=0) return
        if(task==Task.SHELL && item.mode==Mode.CHROOT) {
            session.finishIfRunning()
            return
        }
        // PRoot handles SIGQUIT by stopping the entire traced Linux process tree.
        runCatching { android.system.Os.kill(pid,android.system.OsConstants.SIGQUIT) }
        CoroutineScope(Dispatchers.Main).launch {
            delay(3000)
            if(exit==null && session.pid==pid) session.finishIfRunning()
        }
    }
    fun attach(context:Context):TerminalView {
        val view=TerminalView(context,null)
        view.setTerminalViewClient(this)
        view.setTextSize((14*context.resources.displayMetrics.density).toInt())
        view.setTypeface(Typeface.MONOSPACE)
        view.isFocusableInTouchMode=true
        view.isFocusable=true
        terminal=view
        view.attachSession(session)
        view.requestFocus()
        return view
    }
    fun send(text:String) { if(exit==null) session.write(text) }
    override fun onSessionFinished(finishedSession:TerminalSession) {
        homeWatch?.close()
        stopWatching()
        val requested=ending
        val logout=isCutefishLogout(task,cmd.environment,finishedSession.exitStatus)
        ending=true
        releaseDownloads(!requested && finishedSession.exitStatus==0)
        showDesktop=false
        media?.stop()
        desktop?.stop()
        // A package job owns a different /tmp and process tree. Keep this
        // installation reserved until dpkg and cache cleanup have finished.
        store?.stopScheduling()
        CoroutineScope(Dispatchers.Main.immediate).launch {
            // A local logout can race the independent worker. Keep the
            // shared lease until it has released Home or the deadline passes.
            try {
                if(logout && !requested && !driveLost) kvm?.stopBeforeDesktop()
            } finally { cmd.lease?.close() }
            kvm?.finish()
            store?.finish()
            val release=runCatching { Homes.release(item) }.getOrDefault(HomeRelease.UNCONFIRMED)
            val home=homeSelection(app,item)
            val storage=finalHomeState(homeChoice?.live==true,portable!=null,driveLost,release,
                portable!=null && withContext(Dispatchers.IO) { portablePresent() })
            val storageFailed=storage.problem!=null
            if(storageFailed) {
                // A missing mount or interrupted release cannot authorize a pending move.
                Sessions.homeNotices.add(HomeNotice(item,task,options,storage))
            } else if(home.queued && mode==Mode.CHROOT && task==Task.SHELL &&
                (requested || finishedSession.exitStatus!=0)) {
                Homes.interrupted(app,item)
                Sessions.failure=HOME_INTERRUPTED
            } else if(home.queued) {
                try { Homes.save(app,item,home.destination) }
                catch(e:Exception) { Sessions.failure=storageError(e) }
            }
            if(requested && storage==HomeRelease.RELEASED && !home.queued)
                Sessions.homeNotices.add(HomeNotice(item,task,options,storage))
            exit=finishedSession.exitStatus
            ending=false
            cmd.screen?.let { dir -> launch(Dispatchers.IO) { runCatching { removeTree(dir) } } }
            if(requested || logout || storageFailed) {
                if(Sessions.live[item.folder]===this@Console) Sessions.live.remove(item.folder)
                if(Sessions.visible===this@Console) Sessions.visible=null
            }
            Sessions.idle(app)
        }
    }
    override fun onTextChanged(changedSession:TerminalSession) { terminal?.onScreenUpdated() }
    override fun onColorsChanged(session:TerminalSession) { terminal?.invalidate() }
    override fun onSingleTapUp(e:MotionEvent) {
        terminal?.showSessionKeyboard()
    }
    override fun onScale(scale:Float)=1f
    override fun isTerminalViewSelected()=terminal!=null
    override fun shouldEnforceCharBasedInput()=true
    override fun shouldBackButtonBeMappedToEscape()=false
    override fun shouldUseCtrlSpaceWorkaround()=false
    override fun onKeyDown(keyCode:Int,e:KeyEvent,session:TerminalSession)=false
    override fun onKeyUp(keyCode:Int,e:KeyEvent)=false
    override fun onCodePoint(codePoint:Int,ctrlDown:Boolean,session:TerminalSession)=false
    override fun onLongPress(event:MotionEvent)=false
    override fun readControlKey()=false
    override fun readAltKey()=false
    override fun readFnKey()=false
    override fun readShiftKey()=false
    override fun copyModeChanged(copyMode:Boolean) {}
    override fun onEmulatorSet() {}
    override fun getTerminalCursorStyle():Int=0
    override fun onTerminalCursorStateChange(state:Boolean) {}
    override fun onTitleChanged(session:TerminalSession) {}
    override fun onBell(session:TerminalSession) {}
    // Guest escape sequences must never read or overwrite Android's clipboard.
    override fun onCopyTextToClipboard(session:TerminalSession,text:String?) {}
    override fun onPasteTextFromClipboard(session:TerminalSession) {}
    override fun logError(tag:String?,message:String?) {}
    override fun logWarn(tag:String?,message:String?) {}
    override fun logInfo(tag:String?,message:String?) {}
    override fun logDebug(tag:String?,message:String?) {}
    override fun logVerbose(tag:String?,message:String?) {}
    override fun logStackTraceWithMessage(tag:String?,message:String?,e:Exception?) {}
    override fun logStackTrace(tag:String?,e:Exception?) {}
}
