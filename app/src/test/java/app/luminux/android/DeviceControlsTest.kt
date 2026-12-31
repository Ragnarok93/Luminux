// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Test

class DeviceControlsTest {
    @Test fun acceptOnlyExactControlsWithEmptyMarkers() {
        val actions=DeviceAction.entries
        assertEquals(actions.size,actions.map { it.token }.distinct().size)
        val dir=Files.createTempDirectory("controls")
        try {
            val inbox=CutefishInbox(dir.toFile(),true)
            for(action in actions) {
                val name="luminux-control-"+action.token+".request"
                val file=dir.resolve(name)
                assertNull(inbox.readMarker(name))
                Files.createFile(file)
                assertNull(CutefishInbox(dir.toFile(),false).readMarker(name))
                if(action.repeatable) assertSame(action,inbox.readMarker(name))
                else assertNull(inbox.readMarker(name))
                Files.write(file,byteArrayOf(1))
                assertNull(inbox.readMarker(name))
                Files.delete(file)
                Files.createSymbolicLink(file,Files.createTempFile(dir,"target",""))
                assertNull(inbox.readMarker(name))
                assertNull(CutefishRequest.parse("../"+name,true))
            }
            assertNull(CutefishRequest.parse("luminux-control-shell.request",true))
            assertNull(CutefishRequest.parse("luminux-control-wifi-off.request.request",true))
        } finally { dir.toFile().deleteRecursively() }
    }

    @Test fun noPersistentTrustForRootSystemOrChoosers() {
        val access=DeviceAccess()
        access.allow(DeviceAction.UP)
        assertTrue(access.allows(DeviceAction.DOWN))
        assertFalse(access.allows(DeviceAction.BRIGHTER))
        for(action in DeviceAction.entries) {
            access.allow(action)
            assertEquals(action.kind in setOf(DeviceKind.WINDOW,DeviceKind.MEDIA),access.allows(action))
            assertEquals(action.kind!=DeviceKind.ROOT,action.available(false))
            assertTrue(action.available(true))
        }
        access.revoke()
        assertFalse(access.hasPermission)
        assertFalse(DeviceAction.entries.any(access::allows))
    }

    @Test fun pointerChangesRequireOwnerChrootAndBoundedAndroidValues() {
        for(field in PointerSetting.entries) {
            assertNull(field.command(0,false,true,37))
            assertNull(field.command(0,true,false,37))
            assertNull(field.command(0,true,true,field.minimum-1))
            assertNull(field.command(field.range.first-1,true,true,37))
            assertNull(field.command(field.range.last+1,true,true,37))
            for(value in field.range) {
                val command=checkNotNull(field.command(value,true,true,field.minimum))
                assertTrue(command.startsWith("/system/bin/settings --user 0 put system ${field.key} $value && "))
                assertTrue(command.contains("/system/bin/settings --user 0 get system ${field.key}"))
            }
        }
    }

    @Test fun publishNoIdentifiersOrExtraRecords() {
        val values=mapOf("wifi" to "On","ssid" to "private","password" to "never send",
            "mode" to "chroot","vpn" to "ok\nmode=chroot","result" to "a=b",
            "display" to "x".repeat(97),"input" to "\u0000","seq" to "2")
        assertEquals("mode=proot\nwifi=On\nseq=2\n",deviceRecord(false,values))
    }

    @Test fun enterpriseAndUnknownWifiAreNeverClassifiedAsOpen() {
        assertEquals(WifiSecurity.OTHER,wifiSecurity("[RSN-EAP-CCMP][ESS]"))
        assertEquals(WifiSecurity.OTHER,wifiSecurity("[WEP][ESS]"))
        assertEquals(WifiSecurity.OTHER,wifiSecurity("[RSN][ESS]"))
        assertEquals(WifiSecurity.WPA3,wifiSecurity("[RSN-PSK+SAE-CCMP][ESS]"))
        assertEquals(WifiSecurity.WPA2,wifiSecurity("[WPA2-PSK-CCMP][ESS]"))
        assertEquals(WifiSecurity.OWE,wifiSecurity("[RSN-OWE-CCMP][ESS]"))
        assertEquals(WifiSecurity.OPEN,wifiSecurity("[ESS]"))
    }
}
