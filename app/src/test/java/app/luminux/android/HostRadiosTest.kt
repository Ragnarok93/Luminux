// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.net.NetworkCapabilities
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowNetworkCapabilities
import org.robolectric.shadows.ShadowWifiInfo

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class HostRadiosTest {
    @Test fun vpnAndPhysicalTransportCanCoexist() {
        val caps=ShadowNetworkCapabilities.newInstance()
        val shadow=shadowOf(caps)
        shadow.addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
        shadow.addTransportType(NetworkCapabilities.TRANSPORT_VPN)
        shadow.addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        shadow.addCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
        assertEquals(mapOf("network" to "Wi-Fi","internet" to "Not validated",
            "vpn" to "Active for Luminux","metered" to "No"),HostRadios.route(caps))
        shadow.addCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
        assertEquals("Validated",HostRadios.route(caps)["internet"])
    }

    @Test fun captiveNetworkDoesNotImplyInternetOrExposeIdentifiers() {
        val caps=ShadowNetworkCapabilities.newInstance()
        shadowOf(caps).addCapability(NetworkCapabilities.NET_CAPABILITY_CAPTIVE_PORTAL)
        assertEquals("Sign in required",HostRadios.route(caps)["internet"])
        assertEquals("Not on this route",HostRadios.route(caps)["vpn"])
        val context=RuntimeEnvironment.getApplication()
        val snapshot=HostRadios.status(context)
        assertEquals(setOf("wifi","network","internet","vpn","metered","datasaver","bluetooth",
            "dns","proxy","speed"),snapshot.keys)
        assertTrue(snapshot.values.all { it.length in 1..60 && it.all { c -> c in ' '..'~' && c!='=' } })
        HostRadios.watchHotspot(context) { fail("No tethering observer before API 36") }.close()
    }

    @Test fun metadataRequiresActiveWifiAndDistinguishesUnknownFromOff() {
        val caps=ShadowNetworkCapabilities.newInstance()
        val info=ShadowWifiInfo.newInstance()
        shadowOf(info).setLinkSpeed(866)
        shadowOf(caps).setTransportInfo(info)
        assertEquals(mapOf("speed" to "Unavailable","dns" to "Unavailable","proxy" to "Unavailable"),
            HostRadios.metadata(caps,null,null))
        shadowOf(caps).addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
        assertEquals(mapOf("speed" to "866 Mbps","dns" to "Active","proxy" to "Yes"),
            HostRadios.metadata(caps,true,true))
        shadowOf(info).setLinkSpeed(-1)
        assertEquals(mapOf("speed" to "Unavailable","dns" to "Inactive","proxy" to "No"),
            HostRadios.metadata(caps,false,false))
    }

    @Test fun rootlessAndUnrecognizedRequestsNeverStartCommands()=runBlocking {
        val blocked=listOf("wifi-on; reboot","wifi-on\n","bluetooth-scan","saver-on extra","vpn-off","")
        for(action in blocked+listOf("wifi-on","bluetooth-off","saver-on")) {
            HostRadios.change(action,action in blocked,{ error("Unexpected read") }) { error("Unexpected su") }
        }
        assertEquals("bluetooth-access",HostRadios.change("bluetooth-on",true,{ "bluetooth-access" }) {
            error("Missing permission")
        })
        assertEquals("Already on",HostRadios.change("wifi-on",true,{ "On" }) { error("Already enabled") })
    }

    @Test fun onlyFixedCommandsRunAndEveryChangeIsChecked()=runBlocking {
        val expected=mapOf("wifi-on" to "wifi set-wifi-enabled enabled","wifi-off" to "wifi set-wifi-enabled disabled",
            "bluetooth-on" to "bluetooth_manager enable","bluetooth-off" to "bluetooth_manager disable",
            "saver-on" to "power set-mode 1","saver-off" to "power set-mode 0")
        for((action,args) in expected) {
            val on=action.endsWith("-on")
            var changed=false
            var reads=0
            assertEquals("Updated",HostRadios.change(action,true,{ key ->
                assertEquals(action.substringBefore('-'),key)
                reads++
                if(changed==on) "On" else "Off"
            }) { command ->
                assertFalse(changed)
                assertEquals("exec /system/bin/cmd $args",command)
                changed=true
                true
            })
            assertTrue(changed)
            assertEquals(2,reads)
        }
        assertNotEquals("Updated",HostRadios.change("wifi-on",true,{ "Off" }) { throw SecurityException() })
    }
}
