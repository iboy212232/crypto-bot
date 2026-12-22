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

@Composable
internal fun phoneData(activity: MainActivity, method: String, vararg args: String): JSONObject {
    var data by remember(method, args.toList()) { mutableStateOf(JSONObject()) }
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(owner, method, args.toList()) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                data = python(activity, method, *args)
                delay(12000)
            }
        }
    }
    return data
}

internal fun JSONObject.label(key: String) = if (isNull(key)) "—" else optString(key)
@Composable
internal fun JSONObject.problem() = if (has("message")) bi("Nie udało się odczytać danych","Failed to read data") else bi("Wczytywanie…","Loading…")

@Composable
internal fun Scanner(activity: MainActivity, interval: Int) {
    val prefs = MainActivity.prefs(activity)
    var watched by remember { mutableStateOf(prefs.getStringSet("tokens", emptySet()).orEmpty().toSet()) }
    var section by rememberSaveable { mutableStateOf(0) }
    var detail by rememberSaveable { mutableStateOf<String?>(null) }
    val selected = detail?.let { JSONObject(it) }
    val mint = selected?.takeUnless { it.isNull("mint") }?.getString("mint").orEmpty()
    val data = phoneData(activity, "scanner", JSONArray(watched.toList()).toString(), mint)
    val summary = data.optJSONObject("summary")
    val events = data.optJSONArray("events").objects()
    val rejected = events.filter { it.optString("stage") == "rejected" }
    val rows = when (section) {
        0 -> events.filter { it.optString("stage") in listOf("shortlisted", "entered") }
        1 -> rejected
        else -> events.filter { it.optString("mint") in watched }
    }.distinctBy { if (it.isNull("mint")) it.label("pool") else it.label("mint") }
    androidx.activity.compose.BackHandler(detail != null) { detail = null }
    if (selected != null) {
        val rules = phoneData(activity,"config")
        Screen {
            item { BackHeader(selected.label("symbol")) { detail = null } }
            item { Panel {
                ScanRow(selected)
                Spacer(Modifier.height(10.dp))
                Pair2(bi("Transakcje","Trades"), selected.label("txns"))
                Pair2(bi("Strategia","Strategy"), selected.label("arm"))
            } }
            item { TokenRules(selected,rules,data.optJSONArray("prices")) }
            if(mint.matches(Regex("[1-9A-HJ-NP-Za-km-z]{32,44}"))) item { Panel {
                OutlinedButton(enabled = mint in watched || watched.size < 100, onClick = {
                    watched = if (mint in watched) watched - mint else watched + mint
                    prefs.edit().putStringSet("tokens", watched).apply()
                }) { Text(if (mint in watched) bi("Przestań obserwować","Unwatch") else bi("Obserwuj token","Watch token")) }
                Row {
                    for ((title, url) in listOf("Solscan" to "https://solscan.io/token/", "DexScreener" to "https://dexscreener.com/solana/")) {
                        TextButton(onClick = {
                            val intent = android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url + mint))
                            runCatching { activity.startActivity(intent) }
                        }) { Text(title) }
                    }
                }
            } }
            item { Panel {
                SectionTitle(bi("Ceny z lokalnych skanów","Local scan prices"))
                ScanCandles(data.optJSONArray("prices") ?: JSONArray())
            } }
            item { SectionTitle(bi("Decyzje dla tokena","Decision history")) }
            items(events.filter { it.optString("mint") == mint }) { Panel { ScanRow(it) } }
        }
        return
    }
    Screen {
        item { ScanOverview(summary,interval,if(data.optBoolean("ok")) bi("Brak cyklu skanowania","Waiting for first scan") else data.problem()) }
        item { Segments(listOf(bi("Kandydaci","Candidates"),bi("Odrzucone","Rejected"),bi("Obserwowane","Watchlist")),section) { section=it } }
        val serviceReport=JSONObject(prefs.getString("services","{}") ?: "{}")
        val checks=serviceReport.optJSONArray("checks").objects()
        if(checks.isNotEmpty()) item { Panel {
            Note(bi("Ostatni test połączeń","Last connection test")+" · "+ago((System.currentTimeMillis()/1000-serviceReport.optLong("ts")).coerceAtLeast(0)))
            checks.chunked(2).forEach { pair ->
                MetricRow(*pair.map { it.label("name") to if(it.optBoolean("ok")) it.label("ms")+" ms" else "—" }.toTypedArray())
            }
        } }
        if(section==2) item { Panel {
            MetricRow(bi("Obserwowane","Watching") to watched.size.toString(),
                bi("Kandydaci","Qualified") to rows.count { it.optString("stage")=="shortlisted" }.toString(),
                bi("Alerty","Alerts") to if (prefs.getBoolean("scanner",true)) "ON" else "OFF")
        } }
        if (section == 1 && rejected.isNotEmpty()) item { Panel {
            SectionTitle(bi("Najczęstsze przyczyny","Top reasons"))
            rejected.groupingBy { it.label("reason").substringBefore(':') }.eachCount().entries
                .sortedByDescending { it.value }.take(5).forEach { Pair2(it.key, it.value.toString(), Warning) }
        } }
        item { Note(bi("Ostatnia decyzja w kategorii na token · do 500 zdarzeń","Latest decision per token in this category · up to 500 events")) }
        if (rows.isEmpty()) item { Note(if (section == 2) bi("Otwórz token, aby dodać go do obserwowanych.","Open a token to add it to your watchlist.") else bi("Brak wpisów","No entries")) }
        items(rows) { row -> Panel({ detail = row.toString() }) { ScanRow(row) } }
    }
}

@Composable
internal fun ScanRow(row: JSONObject) {
    val stage = row.label("stage")
    val color = when(stage) { "rejected"->Warning; "entered"->Plus; else->Accent }
    androidx.compose.foundation.layout.Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=androidx.compose.ui.Alignment.CenterVertically) {
        Symbol(row.label("symbol"),color)
        Column(Modifier.weight(1f)) {
            Text(row.label("symbol"),fontWeight=androidx.compose.ui.text.font.FontWeight.Bold)
            row.num("ts")?.let { Note(java.text.SimpleDateFormat(shortDate+" HH:mm", displayLocale).format(java.util.Date((it*1000).toLong()))) }
        }
        Note(when(stage) { "rejected" -> bi("Odrzucony","Rejected"); "entered" -> bi("Wejście","Entered")
            "shortlisted" -> bi("Kandydat","Qualified"); else -> "—" },color)
    }
    Spacer(Modifier.height(9.dp))
    MetricRow(bi("Cena","Price") to (row.num("price")?.let { "%.4g".format(displayLocale,it) } ?: "—"),
        bi("Płynność $","Liq $") to quoteText(row.num("liq_usd")),bi("Obrót 5m","Vol 5m") to quoteText(row.num("vol_5m")),
        bi("Wiek","Age") to (row.num("age_min")?.let { it.toInt().toString()+"m" } ?: "—"))
    if(!row.isNull("arm")) Note(row.label("arm"),Accent)
    if (!row.isNull("reason")) Note(row.label("reason"), Warning)

}
