package pl.cryptobot

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent

open class MainActivity : ComponentActivity() {
    internal open suspend fun readApi(function:String,vararg args:String):String =
        kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            BotService.startPython(this@MainActivity)
            com.chaquo.python.Python.getInstance().getModule("android_api")
                .callAttr(function,filesDir.absolutePath,*args).toString()
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 0)
        setContent { App(this) }
        // po "zapisz i zrestartuj" bot rusza od nowa w świeżym procesie
        if (prefs(this).getBoolean("start_bot", false)) {
            prefs(this).edit().remove("start_bot").apply()
            startForegroundService(Intent(this, BotService::class.java))
        }
    }

    override fun onStart() {
        super.onStart()
        visible = true
    }

    override fun onStop() {
        visible = false
        super.onStop()
    }

    fun restartBot() = startService(Intent(this, BotService::class.java).setAction(BotService.ACTION_RESTART))

    fun toggle(running: Boolean) {
        val intent = Intent(this, BotService::class.java)
        if (running) startService(intent.setAction(BotService.ACTION_STOP)) else startForegroundService(intent)
    }

    @SuppressLint("BatteryLife")
    fun askBatteryExemption() {
        startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
    }

    companion object {
        var visible = false
            private set

        fun prefs(context: Context) = context.getSharedPreferences("app", Context.MODE_PRIVATE)
    }
}
