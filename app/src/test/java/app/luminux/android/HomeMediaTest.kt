// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.*
import org.junit.Test
import java.io.IOException

class HomeMediaTest {
    @Test fun slowMountIsRediscoveredAndRetriesAreBounded() {
        val waits=mutableListOf<Long>()
        var calls=0
        val result=retryHomeOpen(pause={ waits.add(it) }) {
            if(++calls<=3) throw IOException()
            "original"
        }
        assertEquals("original",result)
        assertEquals(4,calls)
        assertEquals(listOf(250L,500L,1000L),waits)
        calls=0
        assertThrows(IOException::class.java) {
            retryHomeOpen(longArrayOf(1,2),{}) { calls++; throw IOException() }
        }
        assertEquals(3,calls)
        assertThrows(IllegalStateException::class.java) {
            retryHomeOpen(pause={ fail("Unsafe folder must be rejected immediately") }) { error(PORTABLE_UNSAFE) }
        }
    }

    @Test fun newDescriptorOnlyBeforeMountForTransientFailures() {
        for(code in listOf('B','I','V','F','D','H','Q','?')) {
            assertFalse(retryLiveOpen(code.code,true))
            assertEquals(code=='B' || code=='I',retryLiveOpen(code.code,false))
        }
        assertFalse(retryLiveOpen(-1,false))
        assertEquals(HomeRelease.BUSY,homeOpenFailure('B'.code))
        assertEquals(HomeRelease.INVALID,homeOpenFailure('V'.code))
        assertEquals(HomeRelease.MOUNT_FAILED,homeOpenFailure('F'.code))
    }

    @Test fun noReleaseWhenDriveOrCloseConfirmationIsMissing() {
        for(result in HomeRelease.entries) {
            assertEquals(result==HomeRelease.RELEASED,finalHomeState(true,false,false,result,false).problem==null)
            assertEquals(HomeRelease.DISCONNECTED,finalHomeState(true,false,true,result,false))
        }
        assertEquals(HomeRelease.RELEASED,finalHomeState(false,true,false,HomeRelease.NONE,true))
        assertEquals(HomeRelease.DISCONNECTED,finalHomeState(false,true,false,HomeRelease.NONE,false))
        assertEquals(HomeRelease.DISCONNECTED,finalHomeState(false,true,true,HomeRelease.NONE,true))
        assertEquals(HomeRelease.NONE,finalHomeState(false,false,false,HomeRelease.NONE,false))
    }

    @Test fun portableCommandsRequireAllSixWritableBinds() {
        val launch=portableStart("exec desktop")
        assertTrue(launch.startsWith("for folder in Documents Downloads Music Movies Videos Pictures;"))
        assertTrue(launch.contains("exit 125"))
        assertTrue(launch.endsWith("done\nexec desktop"))
        assertTrue(portableStart(null).endsWith("done\nexec /bin/sh -i"))
    }
}
