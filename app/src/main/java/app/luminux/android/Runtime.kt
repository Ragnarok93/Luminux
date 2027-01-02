package app.luminux.android

import java.io.File
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

enum class Mode(val label: String) { PROOT("PRoot"), CHROOT("chroot") }

internal class GuestRuntime(private val libs: File, private val temp: File) {
    private val loader = File(libs,"libproot-loader.so")
    private val proot = File(libs,"libproot.so")
    private val helper = File(libs,"libluminux-chroot.so")

    internal fun command(mode: Mode, root: File, probe: Boolean): List<String> {
        if (mode == Mode.PROOT) {
            val shell = if (probe) "/system/bin/sh" else "/bin/sh"
            val check = if (probe) "echo LUMINUX_READY" else "[ -r /etc/os-release ] && echo LUMINUX_READY"
            return listOf(proot.path,"--kill-on-exit","-r",if (probe) "/" else root.path,
                "-w","/",shell,"-c",check)
        }
        return chroot(root, if (probe) "probe" else "check")
    }

    internal fun chroot(root: File, action: String, display: java.util.UUID? = null, node:RenderNode?=null,
                        home:java.util.UUID?=null, androidFiles:Boolean=false): List<String> {
        val desktop=action=="desktop" || action=="desktop-browser"
        require(!androidFiles || action=="desktop-browser")
        require(node==null || desktop || (action in setOf("kvm","kvm-system") && node!=RenderNode.KGSL))
        require(if(display==null) action in setOf("probe","check","shell","home") else desktop || action in setOf("kvm","kvm-system","apt"))
        require(if(action=="home") home!=null else home==null || desktop || action=="shell")
        val safe = Regex("[a-zA-Z0-9/_.=+~-]+")
        require(listOf(helper.path,root.path).all { safe.matches(it) && ".." !in it })
        val token = display?.let { " $it" }.orEmpty() + node?.let { " ${it.token}" }.orEmpty() +
            (if(androidFiles) " android-files" else "") +
            home?.let { " home-$it" }.orEmpty()
        return listOf("su","-c","exec '${helper.path}' $action '${root.path}'$token")
    }

    fun verify(mode: Mode, root: File, probe: Boolean, tick: () -> Unit) {
        val rootless = mode == Mode.PROOT
        if (rootless) check(listOf(proot,loader).all { it.canExecute() }) { "PRoot binaries unavailable for this device." }
        else check(helper.canExecute()) { "Missing ARM64 chroot helper." }
        val builder = ProcessBuilder(command(mode,root,probe)).redirectErrorStream(true)
        if (rootless) {
            builder.environment().apply {
                clear()
                put("PROOT_LOADER",loader.path)
                put("PROOT_TMP_DIR",temp.path)
                put("HOME","/tmp")
                put("PATH",if (probe) "/system/bin" else "/usr/bin:/bin")
                put("LC_ALL","C")
            }
        }
        val help = if (rootless) "PRoot could not run. Check device compatibility."
            else "chroot failed. Check root authorization and system policy, or try PRoot."
        val process = try { builder.start() } catch (_: java.io.IOException) { error(help) }
        try {
            process.outputStream.close()
            val output = StringBuffer()
            val reader = thread(isDaemon=true) {
                runCatching {
                    process.inputStream.bufferedReader().use { stream ->
                        val buf = CharArray(1024)
                        while (true) {
                            val n = stream.read(buf)
                            if (n < 0) break
                            if (output.length < 8192) output.append(buf,0,n)
                        }
                    }
                }
            }
            val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(45)
            while (!process.waitFor(100,TimeUnit.MILLISECONDS)) {
                tick()
                check(System.nanoTime() < end) { "Runtime timed out. $help" }
            }
            reader.join(1000)
            val result = output.toString()
            check(process.exitValue() == 0 && result.lineSequence().any { it.trim()=="LUMINUX_READY" }) {
                val reason = listOf("Permission denied","Operation not permitted","No such file or directory",
                    "Exec format error","Bad system call","CANNOT LINK EXECUTABLE").find { it in result }
                "$help (exit ${process.exitValue()}${reason?.let { ", $it" } ?: ""})"
            }
        } finally {
            if (process.isAlive) process.destroyForcibly()
            process.inputStream.close()
        }
    }
}
