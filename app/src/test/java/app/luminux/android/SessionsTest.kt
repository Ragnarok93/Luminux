package app.luminux.android

import java.io.*
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class SessionsTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun packageNamesOnly() {
        assertEquals("apk add nano git",packages(true,"nano  git"))
        assertEquals("apt-get install -y g++",packages(false,"g++"))
        for(bad in listOf("","--test","-test","git;","a/b","name|name","a*")) {
            assertThrows(IllegalArgumentException::class.java){ packages(false,bad) }
        }
    }

    @Test fun respectGuestDnsAndRejectLinkedHome() {
        val root=temp.root
        val etc=temp.newFolder("etc")
        val conf=File(etc,"resolv.conf")
        updateResolver(root,listOf("192.0.2.1"))
        assertTrue(conf.readText().contains("192.0.2.1"))
        updateResolver(root,listOf("192.0.2.2"))
        assertTrue(conf.readText().contains("192.0.2.2"))
        conf.writeText("nameserver 192.0.2.3")
        updateResolver(root,listOf("192.0.2.4"))
        assertEquals("nameserver 192.0.2.3",conf.readText())
        Files.createSymbolicLink(File(root,"home").toPath(),etc.toPath())
        assertThrows(IllegalStateException::class.java) { prepareHome(root) }
    }

    @Test fun noShellTextInChrootInvocation() {
        val backend=GuestRuntime(File("/lib"),temp.root)
        assertTrue(backend.chroot(temp.root,"shell").last().contains(" shell "))
        assertThrows(IllegalArgumentException::class.java){ backend.chroot(temp.root,"other") }
    }

    @Test fun framebufferHandlesShortReadsAndRejectsInvalidRectangles() {
        val payload=ByteArrayOutputStream()
        DataOutputStream(payload).use { out ->
            out.writeBytes("RFB 003.008\n")
            out.write(byteArrayOf(1,1))
            out.writeInt(0)
            out.writeShort(1280); out.writeShort(720)
            out.write(ByteArray(16)); out.writeInt(0)
            for(x in listOf(10,1280)) {
                out.writeShort(0);out.writeShort(1)
                out.writeShort(x);out.writeShort(1);out.writeShort(1);out.writeShort(1)
                out.writeInt(0)
                out.write(byteArrayOf(1,2,3,0))
            }
        }
        val input=object:ByteArrayInputStream(payload.toByteArray()) {
            override fun read(b:ByteArray,off:Int,len:Int)=super.read(b,off,minOf(2,len))
        }
        val response=ByteArrayOutputStream()
        val reader=FrameReader(DataInputStream(input),DataOutputStream(response))
        reader.handshake()
        reader.request(false)
        val pixels=IntArray(1280*720)
        assertTrue(reader.receive(pixels))
        assertEquals(0xff030201.toInt(),pixels[1290])
        assertThrows(IllegalArgumentException::class.java){reader.receive(pixels)}
    }
}
