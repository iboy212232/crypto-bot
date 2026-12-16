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
internal fun JSONObject.problem() = if (has("message")) "Nie udało się odczytać danych" else "Wczytywanie…"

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
    val counters = summary?.optJSONObject("counters")
    val events = data.optJSONArray("events").objects()
    val rejected = events.filter { it.optString("stage") == "rejected" }
    val rows = when (section) {
        0 -> events.filter { it.optString("stage") in listOf("shortlisted", "entered") }
        1 -> rejected
        else -> events.filter { it.optString("mint") in watched }
    }.distinctBy { if (it.isNull("mint")) it.label("pool") else it.label("mint") }
    androidx.activity.compose.BackHandler(detail != null) { detail = null }
    if (selected != null) {
        Screen {
            item { BackHeader(selected.label("symbol")) { detail = null } }
            item { Panel {
                ScanRow(selected)
                Pair2("Weryfikacja", selected.label("security"))
                Pair2("Wiek w chwili skanu (min)", selected.label("age_min"))
                Pair2("Transakcje", selected.label("txns"))
                Pair2("Strategia", selected.label("arm"))
                Pair2("Cena ze skanu", selected.label("price"))
                Note(mint)
                if (mint.matches(Regex("[1-9A-HJ-NP-Za-km-z]{32,44}"))) {
                    OutlinedButton(enabled = mint in watched || watched.size < 100, onClick = {
                        watched = if (mint in watched) watched - mint else watched + mint
                        prefs.edit().putStringSet("tokens", watched).apply()
                    }) { Text(if (mint in watched) "Przestań obserwować" else "Obserwuj token") }
                    Row {
                        for ((title, url) in listOf("Solscan" to "https://solscan.io/token/", "DexScreener" to "https://dexscreener.com/solana/")) {
                            TextButton(onClick = {
                                val intent = android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(url + mint))
                                runCatching { activity.startActivity(intent) }
                            }) { Text(title) }
                        }
                    }
                }
            } }
            item { Panel {
                SectionTitle("Ceny z lokalnych skanów")
                ScanCandles(data.optJSONArray("prices") ?: JSONArray())
            } }
            item { SectionTitle("Decyzje dla tokena") }
            items(events.filter { it.optString("mint") == mint }) { Panel { ScanRow(it) } }
        }
        return
    }
    Segments(listOf("Kandydaci", "Odrzucone", "Obserwowane"), section) { section = it }
    Screen {
        item { Panel {
            val age = summary?.num("last_scan_age")?.toLong()
            Pair2("Ostatni skan", age?.let { ago(it) + " temu" } ?: "—", if (summary?.optBoolean("stale") == false) Plus else Warning)
            if (!BotService.running) Note("Skaner zatrzymany", Warning)
            else if (age != null) Note("Kolejny skan za ok. " + (interval - age).coerceAtLeast(0) + " s")
            if (counters == null) Note(if (data.optBoolean("ok")) "Brak cyklu skanowania" else data.problem())
            else for ((key, title) in listOf("pools_fetched" to "Pule", "unique_tokens" to "Tokeny", "evaluated" to "Ocenione", "rejected" to "Odrzucone", "shortlisted" to "Kandydaci", "entered" to "Wejścia")) {
                Pair2(title, counters.label(key), if (key == "entered") Plus else Ink)
            }
        } }
        if (section == 1 && rejected.isNotEmpty()) item { Panel {
            SectionTitle("Najczęstsze przyczyny")
            rejected.groupingBy { it.label("reason").substringBefore(':') }.eachCount().entries
                .sortedByDescending { it.value }.take(5).forEach { Pair2(it.key, it.value.toString(), Warning) }
        } }
        item { Note("Ostatnia decyzja w kategorii na token · do 500 zdarzeń") }
        if (rows.isEmpty()) item { Note(if (section == 2) "Otwórz token, aby dodać go do obserwowanych." else "Brak wpisów") }
        items(rows) { row -> Panel({ detail = row.toString() }) { ScanRow(row) } }
    }
}

@Composable
internal fun ScanRow(row: JSONObject) {
    val stage = row.label("stage")
    Pair2(row.label("symbol"), when(stage) {
        "rejected" -> "Odrzucony"
        "entered" -> "Wejście"
        "shortlisted" -> "Kandydat"
        else -> "Brak decyzji"
    }, if (stage == "rejected") Warning else Accent, true)
    row.num("ts")?.let { Note(java.text.SimpleDateFormat("dd.MM HH:mm", PL).format(java.util.Date((it*1000).toLong()))) }
    if (!row.isNull("reason")) Note(row.label("reason"), Warning)
    Note("Płynność " + row.label("liq_usd") + " USD · Obrót 5m " + row.label("vol_5m") + " USD")
}
