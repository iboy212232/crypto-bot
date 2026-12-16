package pl.cryptobot

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.Process
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import kotlin.concurrent.thread

/**
 * Bot jako wątek w procesie apki: osobny proces blokuje DuraSpeed (MediaTek).
 * Wątku Pythona nie da się przerwać, więc stop kończy cały proces i otwiera ekran na nowo,
 * dzięki czemu każdy start to świeży interpreter i świeże ustawienia.
 */
class BotService : Service() {
    private var worker: Thread? = null
    private var wakeLock: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP || intent?.action == ACTION_RESTART) {
            if (intent.action == ACTION_RESTART) MainActivity.prefs(this).edit().putBoolean("start_bot", true).commit()
            stopSelf()
            return START_NOT_STICKY
        }
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(1, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(1, notification())
        }
        if (worker == null) {
            running = true
            wakeLock = getSystemService(PowerManager::class.java)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cryptobot:bot")
                .apply { acquire() }
            worker = thread(name = "dex-bot") {
                try {
                    startPython(this)
                    Python.getInstance().getModule("android_entry").callAttr("run_bot", filesDir.absolutePath, this)
                } catch (e: Throwable) {
                    runCatching {
                        File(filesDir, "bot.log").appendText("ERROR Bot zakończył pracę: ${e.javaClass.simpleName}\n")
                    }
                } finally {
                    stopSelf()
                }
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        wakeLock?.release()
        stopForeground(STOP_FOREGROUND_REMOVE)
        if (MainActivity.visible) {
            startActivity(Intent.makeRestartActivityTask(ComponentName(this, MainActivity::class.java)))
        }
        Process.killProcess(Process.myPid())
    }

    // Called by the embedded Python worker. Android deduplicates by tag and id.
    fun onBotEvent(event: String, key: String, title: String, body: String) {
        if (event !in setOf("candidate", "shadow_trade", "shadow_problem", "position_closed", "bot_stalled", "kill_switch")) return
        val manager = getSystemService(NotificationManager::class.java)
        if (!manager.areNotificationsEnabled()) return
        val prefs = MainActivity.prefs(this)
        if (event == "candidate" && key !in prefs.getStringSet("tokens", emptySet()).orEmpty()) return
        val channel = when (event) {
            "candidate" -> "scanner"
            "shadow_trade", "position_closed" -> "trades"
            else -> "warnings"
        }
        if (!MainActivity.prefs(this).getBoolean(channel,true)) return
        manager.createNotificationChannel(NotificationChannel(channel,
            when (channel) { "trades" -> "Transakcje symulowane"; "scanner" -> "Obserwowane tokeny"; else -> "Problemy i limity" },
            if (channel == "trades") NotificationManager.IMPORTANCE_LOW else NotificationManager.IMPORTANCE_DEFAULT))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val item = Notification.Builder(this, channel).setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title).setContentText(body).setContentIntent(open)
            .setOnlyAlertOnce(true).setAutoCancel(true).build()
        try {
            manager.notify("$event:$key", 2, item)
        } catch (_: SecurityException) {
            // Permission may have been revoked since the channel check.
        }
    }

    private fun notification(): Notification {
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel("bot", "Praca bota", NotificationManager.IMPORTANCE_LOW)
        )
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        val stop = PendingIntent.getService(
            this, 1, Intent(this, BotService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE
        )
        return Notification.Builder(this, "bot")
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle("Bot działa (papier)")
            .setContentIntent(open)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, "Stop", stop).build())
            .build()
    }

    companion object {
        const val ACTION_STOP = "pl.cryptobot.STOP"
        const val ACTION_RESTART = "pl.cryptobot.RESTART"

        @Volatile
        var running = false
            private set

        // ekran i bot startują Pythona z różnych wątków, a drugi Python.start() rzuca wyjątek
        @Synchronized
        fun startPython(context: Context) {
            if (!Python.isStarted()) Python.start(AndroidPlatform(context.applicationContext))
        }
    }
}
