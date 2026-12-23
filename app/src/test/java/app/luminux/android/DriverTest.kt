package app.luminux.android

import java.io.*
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.junit.*
import org.junit.Assert.*
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class DriverTest {
    @get:Rule val tmp=TemporaryFolder()
    private val store get()=DriverStore(tmp.root)
    private val elf=ByteArray(80).apply {
        byteArrayOf(127,69,76,70,2,1,1).copyInto(this)
        this[16]=3
        this[18]=183.toByte()
    }
    private fun archive(name:String,lib:String,bytes:ByteArray=elf,extra:String?=null):InputStream {
        val buffer=ByteArrayOutputStream()
        ZipOutputStream(buffer).use { zip ->
            fun add(path:String,content:ByteArray) {
                zip.putNextEntry(ZipEntry(path))
                zip.write(content)
                zip.closeEntry()
            }
            add("driver/meta.json","""{"name":"$name","libraryName":"$lib","minApi":34,"schemaVersion":1}""".toByteArray())
            add("driver/$lib",bytes)
            if(extra!=null) add(extra,elf)
        }
        return buffer.toByteArray().inputStream()
    }
    @Test fun importsBothFamiliesAndDetectsChanges() {
        val radv=store.importZip(archive("RADV Xclipse","vulkan.radeon.so"))
        val turnip=store.importZip(archive("Turnip","libvulkan_freedreno.so",extra="libhelper.so"))
        assertEquals(Family.XCLIPSE,radv.family)
        assertEquals(Family.ADRENO,turnip.family)
        assertNull(turnip.issue(hardwareFamily("Adreno (TM) 650"),35))
        assertNotNull(turnip.issue(hardwareFamily("Samsung Xclipse 940"),37))
        assertNotNull(radv.issue(Family.XCLIPSE,33))
        assertEquals(4,store.list().size)
        assertEquals(radv.id,store.importZip(archive("RADV Xclipse","vulkan.radeon.so")).id)
        assertEquals(turnip,store.verify(turnip.id))
        File(store.directory(turnip.id),"libhelper.so").delete()
        assertNull(store.verify(turnip.id))
        assertEquals(radv,store.verify(radv.id))
    }
    @Test fun rejectsBadArchivesAndLeavesNoStagingFiles() {
        listOf(archive("Turnip","../escape.so"),archive("Turnip","a.so",ByteArray(64)),
            archive("Turnip","a.so",elf+"libc.so.6\u0000".toByteArray()),
            archive("Turnip","a.so",extra="other/a.so"),archive("Unknown","b.so"),
            archive("RADV","ok.so",extra="../lib.so")).forEach {
            assertThrows(Exception::class.java){store.importZip(it)}
        }
        assertTrue(tmp.root.listFiles()!!.isEmpty())
        assertNull(store.verify("../escape"))
    }
    @Test fun independentInstallationsAndLegacyDefault() {
        val db=Registry(tmp.root)
        for((i,id) in listOf(CANVAS,SYSTEM,"a".repeat(64)).withIndex()) {
            db.install(images.first(),if(i==0) Mode.CHROOT else Mode.PROOT,id) {
                File(it,"rootfs").mkdir()
                1L to images.first().sha
            }
        }
        val all=db.list()
        assertEquals(3,all.map(::driverKey).distinct().size)
        val props=File(all.first{it.driver==CANVAS}.folder,"image.properties")
        props.writeText(props.readLines().filterNot { it.startsWith("driver=") }.joinToString("\n"))
        assertEquals(setOf(CANVAS,SYSTEM,"a".repeat(64)),db.list().map { it.driver }.toSet())
    }

    @Test fun publishedPackages() {
        val dir=File("build/driver-samples")
        if(!dir.exists()) return // Only downloaded by the independent, unsigned compatibility job.
        for(family in Family.entries) {
            val driver=File(dir,"${family.name}.zip").inputStream().use(store::importZip)
            assertEquals(family,driver.family)
            assertEquals(driver,store.verify(driver.id))
            println("Imported and verified ${driver.name} ${driver.lib} ${driver.id}")
        }
    }
}
