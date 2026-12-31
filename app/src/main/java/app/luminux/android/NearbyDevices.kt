// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.Manifest.permission
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.delay

private fun Context.canListBluetooth()=Build.VERSION.SDK_INT<31 ||
    checkSelfPermission(permission.BLUETOOTH_CONNECT)==PackageManager.PERMISSION_GRANTED

private fun Context.canScanBluetooth()=checkSelfPermission(if(Build.VERSION.SDK_INT>=31)
    permission.BLUETOOTH_SCAN else permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED

private fun Intent.remoteDevice():BluetoothDevice? = runCatching {
    if(Build.VERSION.SDK_INT>=33) getParcelableExtra(BluetoothDevice.EXTRA_DEVICE,BluetoothDevice::class.java)
    else @Suppress("DEPRECATION") getParcelableExtra<BluetoothDevice>(BluetoothDevice.EXTRA_DEVICE)
}.getOrNull()

// Bluetooth names are untrusted. Display them only inside the secure native
// dialog, never in the status file, notifications, logs or saved state.
@SuppressLint("MissingPermission") // Checked using canListBluetooth and canScanBluetooth at each operation.
private fun deviceLabel(device:BluetoothDevice):String {
    val name=runCatching { device.name }.getOrNull().orEmpty()
        .filterNot { it.isISOControl() || it.category==CharCategory.FORMAT }.trim().take(64)
    return name.ifEmpty { "Unnamed accessory" }
}

@Composable
@SuppressLint("MissingPermission") // Permission checks differ across Android 11 and 12.
internal fun NearbyDevices(activity:MainActivity) {
    val adapter=remember(activity) {
        runCatching { activity.getSystemService(BluetoothManager::class.java)?.adapter }.getOrNull()
    }
    if(adapter==null) {
        Text("Bluetooth is unavailable on this device.")
        return
    }
    var revision by remember { mutableIntStateOf(0) }
    var message by remember { mutableStateOf("") }
    var scanning by remember { mutableStateOf(false) }
    var pairing by remember { mutableStateOf<BluetoothDevice?>(null) }
    var listening by remember { mutableStateOf(false) }
    val discovered=remember { mutableStateListOf<BluetoothDevice>() }
    val permissions=rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        message=if(it.isEmpty() || it.values.any { allowed -> !allowed })
            "Access denied. You can change permissions in Android." else ""
        revision++
    }
    val enable=rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        revision++
    }
    fun stopScan() {
        if(scanning) runCatching { adapter.cancelDiscovery() }
        scanning=false
    }
    val foreground=activity.resumed
    val granted=activity.canListBluetooth()
    val scanAllowed=activity.canScanBluetooth()
    val enabled=remember(foreground,activity.resumeEpoch,revision) {
        foreground && runCatching { adapter.isEnabled }.getOrDefault(false)
    }
    val paired=remember(enabled,granted,revision) {
        if(enabled && granted) runCatching { adapter.bondedDevices.toSet() }.getOrNull() else null
    }

    DisposableEffect(activity,foreground,granted,scanAllowed) {
        // Bluetooth broadcasts come from a privileged process outside the
        // system UID. Only listen for platform-protected Bluetooth actions.
        val receiver=object:BroadcastReceiver() {
            override fun onReceive(context:Context,intent:Intent) {
                if(!activity.resumed || !activity.canListBluetooth()) return
                when(intent.action) {
                    BluetoothDevice.ACTION_FOUND -> {
                        if(!scanning || !activity.canScanBluetooth()) return
                        val remote=intent.remoteDevice() ?: return
                        if(remote !in discovered && discovered.size<48) discovered.add(remote)
                    }
                    BluetoothAdapter.ACTION_DISCOVERY_FINISHED -> scanning=false
                    BluetoothAdapter.ACTION_STATE_CHANGED -> {
                        revision++
                        if(intent.getIntExtra(BluetoothAdapter.EXTRA_STATE,-1)!=BluetoothAdapter.STATE_ON) {
                            stopScan()
                            discovered.clear()
                            pairing=null
                        }
                    }
                    BluetoothDevice.ACTION_BOND_STATE_CHANGED -> revision++
                }
            }
        }
        val filter=IntentFilter().apply {
            addAction(BluetoothAdapter.ACTION_STATE_CHANGED)
            addAction(BluetoothDevice.ACTION_BOND_STATE_CHANGED)
            if(scanAllowed) {
                addAction(BluetoothDevice.ACTION_FOUND)
                addAction(BluetoothAdapter.ACTION_DISCOVERY_FINISHED)
            }
        }
        val registered=foreground && granted && runCatching {
            ContextCompat.registerReceiver(activity,receiver,filter,ContextCompat.RECEIVER_EXPORTED)
        }.isSuccess
        listening=registered
        onDispose {
            stopScan()
            if(registered) runCatching { activity.unregisterReceiver(receiver) }
        }
    }
    LaunchedEffect(scanning) {
        if(scanning) { delay(30_000); stopScan() }
    }
    LaunchedEffect(pairing,revision,foreground) {
        val device=pairing ?: return@LaunchedEffect
        if(!foreground || !activity.canListBluetooth()) return@LaunchedEffect
        // A system confirmation can pause the activity and hide the final broadcast.
        delay(600)
        if(runCatching { device.bondState }.getOrNull()==BluetoothDevice.BOND_BONDING) delay(60_000)
        message=if(runCatching { device.bondState }.getOrNull()==BluetoothDevice.BOND_BONDED)
            "Paired." else "Pairing not confirmed. Check the accessory and try again."
        pairing=null
        revision++
    }
    if(!foreground) return
    if(message.isNotEmpty()) Text(message,style=MaterialTheme.typography.bodyMedium)
    if(!granted || enabled && !scanAllowed) {
        Text(if(Build.VERSION.SDK_INT>=31) "Allow nearby devices to see and pair Bluetooth accessories."
            else "This Android version needs precise location access to discover Bluetooth accessories.")
        OutlinedButton({
            if(activity.resumed) permissions.launch(if(Build.VERSION.SDK_INT>=31)
                arrayOf(permission.BLUETOOTH_CONNECT,permission.BLUETOOTH_SCAN)
                else arrayOf(permission.ACCESS_FINE_LOCATION))
        }) { Text("Allow access") }
    }
    if(!granted) return
    if(!enabled) {
        Text("Bluetooth is off.")
        Button({
            if(activity.resumed && activity.canListBluetooth()) runCatching {
                enable.launch(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE))
            }.onFailure { message="Use Android to turn on Bluetooth." }
        }) { Text("Turn on Bluetooth") }
        return
    }
    if(!listening) Text("Bluetooth updates unavailable. Reopen this page or use Android.")
    if(scanAllowed && listening) {
        if(!scanning && pairing==null) Text("Put the accessory in pairing mode, then scan.")
        OutlinedButton({
            if(activity.resumed && activity.canScanBluetooth() && activity.canListBluetooth()) {
                if(scanning) stopScan()
                else {
                    discovered.clear()
                    scanning=runCatching { !adapter.isDiscovering && adapter.startDiscovery() }.getOrDefault(false)
                    message=if(scanning) "" else "Scan unavailable. Check Bluetooth and try again."
                }
            }
        },enabled=pairing==null) { Text(if(scanning) "Stop scanning" else "Scan for devices") }
    }
    val available=discovered.filterNot { paired?.contains(it)==true }
    if(available.isNotEmpty()) Text("Nearby",style=MaterialTheme.typography.labelLarge)
    for(device in available) key(device) {
        Row(Modifier.fillMaxWidth().heightIn(min=48.dp),verticalAlignment=Alignment.CenterVertically) {
            Text(deviceLabel(device),Modifier.weight(1f),maxLines=2,overflow=TextOverflow.Ellipsis)
            TextButton({
                if(activity.resumed && activity.canListBluetooth() && device in discovered) {
                    stopScan()
                    if(runCatching { device.createBond() }.getOrDefault(false)) {
                        pairing=device
                        message="Check Android for a pairing prompt."
                    } else message="Pairing failed. Check pairing mode and try again."
                }
            },enabled=pairing==null && listening) { Text(if(pairing==device) "Pairing…" else "Pair") }
        }
    }
    Text("Paired devices",style=MaterialTheme.typography.labelLarge)
    if(paired.isNullOrEmpty()) Text(if(paired==null) "Could not read paired devices." else "No paired devices.")
    else for(device in paired) Text(deviceLabel(device),maxLines=2,overflow=TextOverflow.Ellipsis)
}
