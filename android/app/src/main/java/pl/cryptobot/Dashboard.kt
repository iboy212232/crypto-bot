package pl.cryptobot

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

import java.text.SimpleDateFormat
import java.util.Date

@Composable
internal fun Dashboard(activity: MainActivity, data: JSONObject?, events: () -> Unit, openWallet: () -> Unit) {
    val portfolio = phoneData(activity,"portfolio")
    val points = portfolio.optJSONArray("points")
    val scan = phoneData(activity,"scanner","[]")
    Panel {
        Pair2("Kapitał PAPER",data?.num("equity_usd")?.let { "%.2f USD".format(PL,it) } ?: "—",Ink,true)
        data?.num("today_usd")?.let { Pair2("Wynik dziś", money(it), tint(it),true) }
        Pair2("Transakcje dziś",data?.label("today_n") ?: "—")
        Pair2("Otwarte pozycje",data?.optJSONArray("positions").objects().size.toString())
        TextButton(onClick=openWallet) { Text("Portfel ›") }
        val count = data?.optInt("today_n") ?: 0
        if (count > 0) Pair2("Skuteczność dziś","%.1f%%".format(PL,100.0*data!!.optInt("today_wins")/count))
        if (points != null && points.length()>0) {
            val peak = (0 until points.length()).maxOf { points.getJSONArray(it).getDouble(1) }
            if (peak > 0) Pair2("Od szczytu salda","%.2f%%".format(PL,100*(points.getJSONArray(points.length()-1).getDouble(1)/peak-1)))
            ValueChart(points)
        } else Note(portfolio.problem())
        TextButton(onClick=events) { Text("Zdarzenia bota ›") }
        scan.optJSONArray("events").objects().take(2).forEach { ScanRow(it) }
    }
}

private data class Event(val ts: Double, val type: Int, val title:String, val description:String)

@Composable
internal fun Events(activity: MainActivity, data: JSONObject?, shadow: JSONObject) {
    val scan = phoneData(activity,"scanner","[]")
    var filter by rememberSaveable { mutableStateOf(0) }
    val events = buildList {
        scan.optJSONArray("events").objects().forEach {
            add(Event(it.optDouble("ts"),1,it.label("symbol") + " · " + it.label("stage"),it.label("reason")))
        }
        data?.optJSONArray("trades").objects().forEach {
            add(Event(it.optDouble("ts"),2,it.label("name"),it.label("reason") + " · " + money(it.optDouble("pnl_usd"))))
        }
        shadow.optJSONArray("history").objects().forEach {
            add(Event(it.optDouble("closed"),3,it.label("name") + " · " + it.label("arm"),it.label("reason") + " · " + sol(it.optLong("proceeds")-it.optLong("cost"))))
        }
    }.filter { filter == 0 || it.type == filter }.sortedByDescending { it.ts }
    Screen {
        item { Chips(listOf("Wszystko","Skaner","PAPER","SHADOW"), filter) { filter = it } }
        if (events.isEmpty()) item { Note("Brak zdarzeń") }
        items(events) { e -> Panel {
            Pair2(e.title, SimpleDateFormat("dd.MM HH:mm",PL).format(Date((e.ts*1000).toLong())),Accent)
            if (e.description != "—") Note(e.description)
        } }
    }
}

@Composable
internal fun AppOptions(activity: MainActivity, snap: Snapshot, theme: Int, setTheme: (Int) -> Unit, back: () -> Unit) {
    val prefs = MainActivity.prefs(activity)
    Screen {
        item { BackHeader("Aplikacja", back) }
        item { Panel {
            SectionTitle("Motyw")
            Chips(listOf("Ciemny","Jasny","Systemowy"),theme,setTheme)
        } }
        item { Panel {
            SectionTitle("Powiadomienia")
            for ((key,title) in listOf("trades" to "Transakcje", "warnings" to "Ostrzeżenia", "scanner" to "Obserwowane tokeny")) {
                var checked by remember { mutableStateOf(prefs.getBoolean(key,true)) }
                Toggle(title,"Powiadomienia lokalne",checked) {
                    prefs.edit().putBoolean(key,it).apply()
                    checked = it
                }
            }
            TextButton(onClick = {
                activity.startActivity(android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE,activity.packageName))
            }) { Text("Ustawienia systemowe") }
        } }
        item { Panel {
            SectionTitle("Informacje i diagnostyka")
            val version = remember { activity.packageManager.getPackageInfo(activity.packageName,0).versionName }
            Pair2("CryptoBot", version ?: "—")
            Pair2("Silnik",if (snap.running) "Działa" else "Zatrzymany")
            snap.data?.num("state_age")?.let { Pair2("Ostatni zapis",ago(it.toLong()) + " temu") }
            Note("Symulacje PAPER i SHADOW. Brak obsługi prawdziwych transakcji.")
            snap.log.lastOrNull { " ERROR " in it }?.let { Note(it.take(250),Warning) }
        } }
    }
}
