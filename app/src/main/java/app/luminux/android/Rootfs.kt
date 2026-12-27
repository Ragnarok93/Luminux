package app.luminux.android

import java.io.*
import java.nio.file.*
import java.nio.file.attribute.BasicFileAttributes
import java.security.MessageDigest
import java.util.zip.GZIPInputStream
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream

data class ImageSpec(
    val name: String, val release: String, val url: String,
    val sha: String, val bytes: Long, val installed: Long,
    val profile:DesktopProfile?=null
)

val images = listOf(
    ImageSpec("Alpine Linux", "3.24.4", "https://raw.githubusercontent.com/alpinelinux/docker-alpine/0c9af76133a2dd9a31dedf3600e423087b29a879/aarch64/alpine-minirootfs-3.24.4-aarch64.tar.gz",
        "4b14c18f7e90a063b61462ea1462a5732c154bf6adad594974fe6487cd98a8de",4029843,8652280,DesktopProfile.ALPINE),
    ImageSpec("Debian", "13 slim", "https://raw.githubusercontent.com/debuerreotype/docker-debian-artifacts/c6456e3451089a15330de6fa33c75d47fa1ef247/trixie/slim/oci/blobs/rootfs.tar.gz",
        "9ecb652be573c707bd41b8b97f2597c2edd52a5ca421b966f5c8fc8a118ba6ed",30284291,100980530,DesktopProfile.DEBIAN),
    ImageSpec("Ubuntu", "24.04.5 LTS", "https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/ubuntu-base-24.04.5-base-arm64.tar.gz",
        "a91d5a93010193712d346d761372b7c9db6dfcf093893161c64ca107f05914f2",29936675,100784109,DesktopProfile.UBUNTU)
)

// This preset uses the very same pinned Debian archive. The signed nightly
// application set is installed separately, after explicit confirmation.
internal val cutefishBase = images.single { it.profile == DesktopProfile.DEBIAN }
    .copy(name="CutefishOS", release="preview · Debian 13")
internal val cutefishPresetId get() = images.size + 1 // images.size is reserved for imports

const val MIB = 1048576L
private const val RESERVE = 128 * MIB
private fun space(dir: File, bytes: Long) {
    require(dir.usableSpace > bytes + RESERVE) { "Insufficient internal storage. Free space and retry." }
}

fun stageArchive(input: InputStream, archive: File, spec: ImageSpec, progress: (Long)->Unit): String {
    val limit = if (spec.bytes > 0) spec.bytes else 512 * MIB
    space(archive.parentFile!!, spec.bytes + spec.installed)
    val digest = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(128*1024)
    var count = 0L
    archive.outputStream().use { out ->
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            count += n
            require(count <= limit) { "Archive exceeds its declared size or 512 MiB import limit." }
            space(archive.parentFile!!,n.toLong())
            out.write(buffer,0,n)
            digest.update(buffer,0,n)
            progress(count)
        }
    }
    val actual = digest.digest().joinToString("") { "%02x".format(it) }
    require(spec.bytes == 0L || count == spec.bytes) { "Incomplete download." }
    require(spec.sha.isEmpty() || spec.sha.equals(actual,true)) { "SHA-256 mismatch. Archive rejected." }
    return actual
}

fun removeTree(dir: File) {
    if (!Files.exists(dir.toPath(), LinkOption.NOFOLLOW_LINKS)) return
    Files.walkFileTree(dir.toPath(), object: SimpleFileVisitor<Path>() {
        override fun visitFile(file: Path, attrs: BasicFileAttributes): FileVisitResult {
            Files.delete(file)
            return FileVisitResult.CONTINUE
        }
        override fun postVisitDirectory(folder: Path, error: IOException?): FileVisitResult {
            if (error != null) throw error
            Files.delete(folder)
            return FileVisitResult.CONTINUE
        }
    })
}

private class Limited(input: InputStream, var left: Long) : FilterInputStream(input) {
    private fun charge(n: Long) {
        if (n > 0) left -= n
        require(left >= 0) { "Expanded archive is too large." }
    }
    override fun read(): Int = super.read().also { if (it >= 0) charge(1) }
    override fun read(b: ByteArray, off: Int, len: Int) = super.read(b,off,len).also { charge(it.toLong()) }
    override fun skip(n: Long) = super.skip(n).also { charge(it) }
}

// The destination is always new. No symlink exists while any file data is written.
fun unpack(archive: File, target: File, progress: (Long)->Unit): Long {
    val root = Files.createDirectory(target.toPath()).toRealPath()
    val aptLists = root.resolve("var/lib/apt/lists")
    fun member(name: String): Path {
        require(name.length in 1..4096 && !name.startsWith('/') && ".." !in name.split('/')) { "Unsafe archive path." }
        val path = root.resolve(name).normalize()
        require(path.startsWith(root) && path.nameCount - root.nameCount <= 100) { "Invalid archive path." }
        return path
    }
    val symlinks = linkedMapOf<Path,Path>()
    val hardlinks = linkedMapOf<Path,Path>()
    val buffer = ByteArray(64*1024)
    var count = 0
    var total = 0L
    val stream = archive.inputStream().buffered()
    stream.use {
        it.mark(2)
        val gzip = it.read() == 31 && it.read() == 139
        it.reset()
        val decoded = Limited(if (gzip) GZIPInputStream(it,65536) else it, 3*1024*MIB)
        TarArchiveInputStream(decoded).use { tar ->
            while (true) {
                val e = tar.nextEntry ?: break
                require(++count <= 120000 && e.isCheckSumOK && !e.isSparse) { "Invalid or unsupported tar archive." }
                if (count % 128 == 0) { progress(total); space(target,0L) }
                val path = member(e.name)
                if (path == root) { require(e.isDirectory); continue }
                Files.createDirectories(path.parent)
                require(path !in symlinks && path !in hardlinks) { "Duplicate archive entry." }
                when {
                    e.isDirectory -> Files.createDirectories(path)
                    e.isSymbolicLink -> {
                        val link = e.linkName
                        require(link.length in 1..4096) { "Invalid symbolic link." }
                        val to = if (link.startsWith('/')) root.resolve(link.trimStart('/')) else path.parent.resolve(link)
                        val normalized = to.normalize()
                        require(normalized.startsWith(root)) { "Link outside root filesystem." }
                        symlinks[path] = path.parent.relativize(normalized).let { p -> if (p.toString().isEmpty()) Paths.get(".") else p }
                    }
                    e.isLink -> hardlinks[path] = member(e.linkName)
                    e.isCharacterDevice || e.isBlockDevice || e.isFIFO -> {
                        require(path.startsWith(root.resolve("dev"))) { "Unsupported special file." }
                        // Never create host devices.
                    }
                    e.isFile -> {
                        require(e.size in 0..(2048*MIB - total)) { "Root filesystem exceeds 2 GiB." }
                        space(target,e.size)
                        Files.newOutputStream(path, StandardOpenOption.CREATE_NEW).use { output ->
                            while (true) {
                                val n = tar.read(buffer)
                                if (n < 0) break
                                output.write(buffer,0,n)
                                total += n
                                if (n == buffer.size) progress(total)
                            }
                        }
                        // APT uses cached index mtimes for If-Modified-Since.
                        // Never advertise extraction time as mirror freshness.
                        if (path.parent == aptLists) Files.setLastModifiedTime(path, e.lastModifiedTime)
                        if (e.mode and 73 != 0) check(path.toFile().setExecutable(true,true)) { "Cannot set executable permissions." }
                    }
                    else -> error("Unsupported tar entry.")
                }
            }
            // Consume the gzip trailer and validate its CRC.
            while (decoded.read(buffer) >= 0) progress(total)
        }
    }
    hardlinks.forEach { (name,to) ->
        require(Files.isRegularFile(to, LinkOption.NOFOLLOW_LINKS)) { "Missing hard link target." }
        try { Files.createLink(name,to) } catch (_: IOException) {
            val bytes = Files.size(to)
            require(bytes <= 2048*MIB-total)
            space(target,bytes)
            Files.copy(to,name)
            total += bytes
        }
    }
    symlinks.forEach { (name,to) -> Files.createSymbolicLink(name,to) }
    val shell = root.resolve("bin/sh").toRealPath()
    require(shell.startsWith(root) && Files.isRegularFile(shell)) { "Missing /bin/sh." }
    val header = ByteArray(20)
    DataInputStream(Files.newInputStream(shell)).use { it.readFully(header) }
    require(header.take(6) == listOf<Byte>(127,69,76,70,2,1) && header[18] == 183.toByte() && header[19] == 0.toByte()) {
        "This image needs an ARM64 Linux shell."
    }
    val release = root.resolve("etc/os-release").toRealPath()
    require(release.startsWith(root) && Files.isRegularFile(release)) { "Missing /etc/os-release." }
    return total
}
