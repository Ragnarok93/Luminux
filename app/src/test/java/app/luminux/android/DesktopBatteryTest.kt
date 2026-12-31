// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.content.Intent
import android.hardware.BatteryState
import android.os.BatteryManager
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[35])
class DesktopBatteryTest {
    @get:Rule val temp=TemporaryFolder()

    @Test fun phoneUsesScaleAndActualStatusEvenWhenPluggedIn() {
        val intent=Intent(Intent.ACTION_BATTERY_CHANGED)
            .putExtra(BatteryManager.EXTRA_LEVEL,5)
            .putExtra(BatteryManager.EXTRA_SCALE,8)
            .putExtra(BatteryManager.EXTRA_PLUGGED,BatteryManager.BATTERY_PLUGGED_USB)
        for((android,wire) in listOf(1 to 0,2 to 2,3 to 1,4 to 4,5 to 3,78 to 0)) {
            intent.putExtra(BatteryManager.EXTRA_STATUS,android)
            assertEquals(BatteryReading(63,wire),BatteryReading.phone(intent))
        }
        intent.putExtra(BatteryManager.EXTRA_LEVEL,0)
        assertEquals(BatteryReading(0,0),BatteryReading.phone(intent))
        intent.putExtra(BatteryManager.EXTRA_PRESENT,false)
        assertNull(BatteryReading.phone(intent))
        intent.putExtra(BatteryManager.EXTRA_PRESENT,true)
        for((level,scale) in listOf(-1 to 100,0 to 0,89 to -1,101 to 100)) {
            intent.putExtra(BatteryManager.EXTRA_LEVEL,level).putExtra(BatteryManager.EXTRA_SCALE,scale)
            assertNull(BatteryReading.phone(intent))
        }
        assertNull(BatteryReading.phone(Intent(Intent.ACTION_BATTERY_CHANGED)))
    }

    @Test fun accessoryRejectsUnavailableLevelsAndPreservesZero() {
        val state=BatteryState.STATUS_DISCHARGING
        assertNull(BatteryReading.accessory(false,0.52f,state))
        for(raw in listOf(Float.NaN,Float.NEGATIVE_INFINITY,Float.POSITIVE_INFINITY,-1f,1.1f))
            assertNull(BatteryReading.accessory(true,raw,state))
        assertEquals(BatteryReading(0,1),BatteryReading.accessory(true,0f,state))
        assertEquals(BatteryReading(68,2),BatteryReading.accessory(true,0.679f,BatteryState.STATUS_CHARGING))
        assertEquals(BatteryReading(100,3),BatteryReading.accessory(true,1f,BatteryState.STATUS_FULL))
    }

    @Test fun noGuessingAndNoStaleDockOnDisconnect() {
        val level=BatteryReading(41,1)
        val generic=DockSource("ext","USB Keyboard",level)
        val mouse=DockSource("mouse","Mouse",BatteryReading(95,0))
        val dock=DockSource("dock","Dopesplay DR1566",level)
        for(list in listOf(emptyList(),listOf(generic),listOf(mouse,dock.copy(reading=null)),
            listOf(dock,dock.copy(key="second")),listOf(dock,dock.copy(reading=mouse.reading)))) {
            assertNull(chooseDock(list,DOCK_AUTO))
        }
        assertEquals(level,chooseDock(listOf(generic,mouse),generic.key))
        assertEquals(level,chooseDock(listOf(mouse,dock,dock),DOCK_AUTO))
        assertEquals(level,chooseDock(listOf(dock.copy(name="DR-1566 USB input")),DOCK_AUTO))
        assertNull(chooseDock(listOf(mouse,dock),DOCK_OFF))
        assertNull(chooseDock(listOf(mouse,dock),generic.key))
        assertNull(chooseDock(listOf(mouse),dock.key))
    }

    @Test fun fixedRecordAndNoSymlinkWriteThrough() {
        val dir=temp.newFolder()
        val target=temp.newFile().apply { writeText("preserved") }
        val status=dir.resolve("luminux-battery")
        Files.createSymbolicLink(status.toPath(),target.toPath())
        val phone=BatteryReading(68,2)
        publishBattery(dir,batteryRecord(phone,BatteryReading(87,1)))
        assertFalse(Files.isSymbolicLink(status.toPath()))
        assertEquals("preserved",target.readText())
        assertEquals("v1 68 2 87 1\n",status.readText())
        publishBattery(dir,batteryRecord(phone,null))
        assertEquals("v1 68 2 -1 0\n",status.readText())
        assertEquals("v1 -1 0 -1 0\n",batteryRecord(null,null))
        assertEquals(listOf("luminux-battery"),dir.list()!!.toList())
    }

    @Test fun linuxCanOnlyAskForAnEmptyPickerRequest() {
        val dir=temp.newFolder()
        val file=dir.resolve("luminux-lapdock.request")
        val inbox=CutefishInbox(dir,false)
        assertNull(inbox.readMarker(file.name))
        file.writeText("USB Keyboard")
        assertNull(inbox.readMarker(file.name))
        file.writeText("")
        assertSame(CutefishRequest.Lapdock,inbox.readMarker(file.name))
        assertNull(CutefishRequest.parse("luminux-lapdock-auto.request",true))
    }
}
