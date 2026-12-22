package pl.cryptobot

import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.*
import org.json.JSONObject

@Composable
internal fun Lessons(state: JSONObject?, back: () -> Unit) {
    BackHeader(bi("Pamięć bota","Bot memory"),back)
    val rows = state?.optJSONArray("memory").objects()
    var tab by remember { mutableIntStateOf(0) }
    Segments(listOf(bi("Wszystkie","All"),bi("Wzorce","Patterns"),bi("Ostrzeżenia","Warnings")),tab) { tab = it }
    val shown = rows.filter { tab == 0 || it.label("kind") == if (tab == 1) "pattern" else "warn" }
    Screen {
        if (shown.isEmpty()) item { Panel { Note(bi("Brak aktywnych wpisów","No active entries")) } }
        items(shown) { row -> Panel {
            if (row.label("kind") == "warn") Note(bi("Ostrzeżenie","Warning"),Warning)
            else Note(bi("Wzorzec","Pattern"),Accent)
            SectionTitle(row.label("key"))
            Pair2(bi("Próba","Sample"),row.label("n"))
            Pair2(bi("Trafność","Win rate"),row.label("win")+"%")
            Pair2(bi("Średni wynik","Average return"),row.label("avg")+"%")
            row.num("ema")?.let { Pair2("EMA","$it%") }
            row.num("ttl_d")?.let { Pair2(bi("Wygasa za","Expires in"),"$it d") }
        } }
    }
}

@Composable
internal fun CopyStats(activity: MainActivity, back: () -> Unit) {
    BackHeader(bi("Kopiuj · PAPER","Copy trading · PAPER"),back)
    var data by remember { mutableStateOf<JSONObject?>(null) }
    LaunchedEffect(activity) {
        while (true) {
            data = python(activity,"copy_stats")
            kotlinx.coroutines.delay(15000)
        }
    }
    val d = data
    Screen {
        item { Panel {
            Note(bi("Dane z telefonu · kopiowanie LIVE wyłączone","Local data · LIVE copying disabled"),Accent)
            when {
                d == null -> Note(bi("Wczytywanie…","Loading…"))
                !d.optBoolean("available") || d.isNull("status") -> Note(bi("Brak danych modułu","No module data"))
                else -> {
                    Pair2(bi("Status modułu","Module status"),d.label("status"))
                    d.num("lag")?.let { Pair2(bi("Wiek sygnału","Signal age"),ago(it.toLong())) }
                }
            }
        } }
        if (d == null || !d.optBoolean("available")) return@Screen
        val paper = d.optJSONObject("paper") ?: JSONObject()
        val summary = d.optJSONObject("summary") ?: JSONObject()
        val counts = d.optJSONObject("decisions")
        val total = counts?.keys()?.asSequence()?.sumOf { counts.optInt(it) }
        item { Panel {
            SectionTitle(bi("Wynik symulacji","Simulation results"))
            Pair2("PnL · SOL",paper.label("realized_net_pnl_sol"))
            Pair2(bi("Otwarte pozycje","Open positions"),paper.label("open_positions"))
            Pair2(bi("Kupna","Buys"),counts?.optInt("COPY_BUY")?.toString() ?: "—")
            Pair2(bi("Sprzedaże","Sells"),counts?.let { (it.optInt("COPY_SELL")+it.optInt("COPY_PARTIAL_SELL")).toString() } ?: "—")
            Pair2(bi("Decyzje","Decisions"),total?.toString() ?: "—")
            Pair2(bi("Sygnały","Signals"),summary.label("total_signals"))
            Pair2(bi("Zdarzenia","Events"),d.label("events"))
            Pair2(bi("Obserwowane portfele","Watched wallets"),summary.label("watchlist_enabled"))
        } }
        val reasons = d.optJSONArray("reasons").objects()
        if (reasons.isNotEmpty()) item { Panel {
            SectionTitle(bi("Powody decyzji","Decision reasons"))
            for (row in reasons) {
                val n = row.optInt("count")
                Pair2(row.label("reason"),if (total != null && total > 0) "$n · ${100L*n/total}%" else n.toString())
            }
        } }
        val signals = d.optJSONArray("signals").objects()
        item { SectionTitle(bi("Ostatnie sygnały","Recent signals")) }
        if (signals.isEmpty()) item { Note(bi("Brak sygnałów PAPER","No PAPER signals")) }
        items(signals) { signal -> Panel {
            SectionTitle(signal.label("action"))
            Note(signal.label("token"))
            Note(signal.label("address"))
        } }
    }
}
