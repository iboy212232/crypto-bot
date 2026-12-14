package pl.cryptobot

import android.Manifest
import android.annotation.SuppressLint
import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.io.File
import java.io.RandomAccessFile
import kotlinx.coroutines.delay

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 0)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                Surface(Modifier.fillMaxSize()) { StartScreen() }
            }
        }
    }

    @androidx.compose.runtime.Composable
    private fun StartScreen() {
        var running by remember { mutableStateOf(false) }
        var lines by remember { mutableStateOf(emptyList<String>()) }
        LaunchedEffect(Unit) {
            while (true) {
                running = botRunning()
                lines = logTail(File(filesDir, "bot.log"))
                delay(2000)
            }
        }
        Column(Modifier.safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(if (running) "Bot działa (papier)" else "Bot zatrzymany", style = MaterialTheme.typography.headlineSmall)
            Button(onClick = { toggle(running) }, modifier = Modifier.fillMaxWidth()) {
                Text(if (running) "Zatrzymaj bota" else "Uruchom bota")
            }
            OutlinedButton(onClick = { askBatteryExemption() }, modifier = Modifier.fillMaxWidth()) {
                Text("Praca w tle bez oszczędzania baterii")
            }
            LazyColumn(reverseLayout = true) {
                items(lines.asReversed()) { Text(it, fontFamily = FontFamily.Monospace, fontSize = 11.sp) }
            }
        }
    }

    private fun toggle(running: Boolean) {
        val intent = Intent(this, BotService::class.java)
        if (running) startService(intent.setAction(BotService.ACTION_STOP)) else startForegroundService(intent)
    }

    // runningAppProcesses zwraca procesy tej apki, więc widać, czy :bot żyje
    private fun botRunning(): Boolean =
        (getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager)
            .runningAppProcesses.orEmpty().any { it.processName.endsWith(":bot") }

    private fun logTail(file: File, bytes: Long = 8192): List<String> {
        if (!file.exists()) return emptyList()
        RandomAccessFile(file, "r").use { f ->
            f.seek(maxOf(0, f.length() - bytes))
            val buffer = ByteArray((f.length() - f.filePointer).toInt())
            f.readFully(buffer)
            return buffer.decodeToString().lines().filter { it.isNotBlank() }.takeLast(60)
        }
    }

    @SuppressLint("BatteryLife")
    private fun askBatteryExemption() {
        startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
    }
}
