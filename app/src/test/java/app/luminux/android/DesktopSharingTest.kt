package app.luminux.android

import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.IOException

class DesktopSharingTest {
    @Test fun providerNamesStaySingleComponents() {
        assertEquals("notes (2).md",transferName("notes (2).md"))
        assertEquals("Document",transferName(".."))
        for(name in listOf("",".","../hello","/path","-flag","one\ntwo","token\u0000","a".repeat(161))) {
            assertFalse(validShareName(name))
            assertTrue(validShareName(transferName(name)))
        }
    }
    @Test fun preserveBytesAndRejectOversizeStreams() {
        val bytes=ByteArray(131073) { it.toByte() }
        val output=ByteArrayOutputStream()
        copyLimited(bytes.inputStream(),output,bytes.size)
        assertArrayEquals(bytes,output.toByteArray())
        output.reset()
        assertThrows(IOException::class.java) {
            copyLimited(bytes.inputStream(),output,bytes.size-1)
        }
        assertTrue(output.size()<bytes.size)
    }
}
