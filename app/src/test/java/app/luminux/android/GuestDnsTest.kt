package app.luminux.android

import java.io.File
import java.net.InetAddress
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class GuestDnsTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun onlyAdoptUntouchedDebianCatalogDefaults() {
        val file=File(temp.newFolder("etc"),"resolv.conf")
        val dns=listOf("192.0.2.53")
        file.writeText(DEBIAN_STOCK_DNS)
        updateResolver(temp.root,dns)
        assertEquals(DEBIAN_STOCK_DNS,file.readText())
        updateResolver(temp.root,dns,stockDebian=true)
        assertEquals("# Managed by Luminux\nnameserver 192.0.2.53\n",file.readText())
        val wifi=file.readText()
        updateResolver(temp.root,emptyList(),true)
        assertEquals(wifi,file.readText())
        updateResolver(temp.root,listOf("198.51.100.53"),true)
        assertEquals("# Managed by Luminux\nnameserver 198.51.100.53\n",file.readText())
        for(custom in listOf(DEBIAN_STOCK_DNS+"search corp.example\n","nameserver\t192.0.2.1\n",
            "options rotate\n","nameserver 1.1.1.1\nnameserver 1.0.0.1\n")) {
            file.writeText(custom)
            updateResolver(temp.root,dns,true)
            assertEquals(custom,file.readText())
        }
    }

    @Test fun skipSymlinkAndDoNotReplaceAWorkingResolverWithUnusableAddresses() {
        val file=File(temp.newFolder("etc"),"resolv.conf")
        val other=temp.newFile("other")
        other.writeText(DEBIAN_STOCK_DNS)
        Files.createSymbolicLink(file.toPath(),other.toPath())
        updateResolver(temp.root,listOf("192.0.2.53"),true)
        assertTrue(Files.isSymbolicLink(file.toPath()))
        assertEquals(DEBIAN_STOCK_DNS,other.readText())
        val addresses=listOf("0.0.0.0","fe80::1","224.0.0.1","192.0.2.1","192.0.2.1",
            "2001:db8::1","192.0.2.2","192.0.2.3").map { InetAddress.getByName(it) }
        assertEquals(listOf("192.0.2.1",addresses[5].hostAddress,"192.0.2.2"),guestServers(addresses))
    }
}
