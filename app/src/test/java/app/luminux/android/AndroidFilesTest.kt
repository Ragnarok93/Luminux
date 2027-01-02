// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.File

class AndroidFilesTest {
    @Test fun sharingRequiresBothUserChoicesAndCatalogDebianBeforeProbingStorage() {
        val profiles=DesktopProfile.entries.toList()+listOf(null)
        for(profile in profiles) for(selected in listOf(false,true)) for(granted in listOf(false,true)) {
            if(profile==DesktopProfile.DEBIAN && selected && granted) continue
            assertNull(approvedAndroidRoot(profile,selected,granted,10123) { error("Unexpected storage probe") })
        }
    }

    @Test fun mountIsLimitedToTheCurrentUsersPrimaryVolume() {
        fun approved(uid:Int, path:String?) =
            approvedAndroidRoot(DesktopProfile.DEBIAN,true,true,uid) { path?.let { File(it) } }
        val primary="/storage/emulated/0"
        val work="/storage/emulated/10"
        assertEquals(File(primary),approved(10123,primary))
        assertEquals(File(work),approved(1010123,work))
        assertNull(approved(1010123,primary))
        assertNull(approved(10123,work))
        assertNull(approved(0,primary))
        assertNull(approved(10123,null))
        for(path in listOf("/sdcard","/storage/ABCD-0123","/data/media/0","/storage/emulated",
                "$primary/Download","$primary/../0","$primary/Android/data","/")) {
            assertNull(path,approved(10123,path))
        }
    }
}
