// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import android.app.*
import android.content.Intent
import android.os.IBinder

// Keep a user-started local file transfer independent of the Activity and
// terminal lifecycle. After process death the journal, never a new service
// request, determines the active location.
class HomeMoveService : Service() {
    override fun onBind(intent:Intent?):IBinder?=null
    override fun onStartCommand(intent:Intent?,flags:Int,id:Int):Int {
        val manager=getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel("home-moves","Home transfers",NotificationManager.IMPORTANCE_LOW))
        val open=PendingIntent.getActivity(this,0,Intent(this,MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),PendingIntent.FLAG_IMMUTABLE)
        val notification=Notification.Builder(this,"home-moves")
            .setSmallIcon(R.drawable.ic_luminux).setContentTitle("Moving Home")
            .setContentText("Keep the drive connected. Open Luminux to see progress or cancel.")
            .setContentIntent(open).setOngoing(true).build()
        try {
            startForeground(8,notification)
            if(Homes.working.isEmpty()) stopSelf(id)
        } catch(_:IllegalStateException) {
            // A queued transfer may start after Android backgrounds the app.
            stopSelf(id)
        }
        return START_NOT_STICKY
    }
    override fun onTimeout(startId:Int,fgsType:Int) {
        Homes.working.values.forEach { it.timeout() }
        stopSelf()
    }
}
