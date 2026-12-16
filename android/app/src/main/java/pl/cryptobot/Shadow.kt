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

import java.math.BigDecimal

internal fun sol(value: Long) = BigDecimal.valueOf(value, 9).stripTrailingZeros().toPlainString() + " SOL"

private val limits = linkedMapOf(
    "amount" to "Kwota zakupu", "reserve" to "Rezerwa", "daily" to "Dzienna strata",
    "loss" to "Łączna strata", "drawdown" to "Spadek od szczytu", "position_loss" to "Strata na pozycji",
    "slip_bps" to "Poślizg (pb)", "max_cost_bps" to "Maksymalny koszt (pb)", "fee" to "Limit opłaty",
    "cu" to "Limit jednostek CU", "tip" to "Jito tip", "ata" to "Utwórz ATA (0/1)",
    "close_fee" to "Zamknięcie konta", "delay_ms" to "Opóźnienie (ms)", "failed" to "Nieudane próby (0–3)"
)
private val units = setOf("slip_bps","max_cost_bps","cu","ata","delay_ms","failed","cost_bps")

@Composable
internal fun AmountForm(config: JSONObject, replay: Boolean, busy: Boolean, submit: (JSONObject) -> Unit) {
    val fields = if (replay) linkedMapOf("balance" to "Kapitał", "amount" to "Kwota zakupu",
        "reserve" to "Rezerwa", "cost_bps" to "Koszt (pb)") else limits
    var raw by rememberSaveable { mutableStateOf(config.toString()) }
    val values = JSONObject(raw)
    var error by rememberSaveable { mutableStateOf("") }
    fields.forEach { (key,title) ->
        val unit = key in units
        val initial = if (unit) values.optLong(key).toString() else sol(values.optLong(key)).removeSuffix(" SOL")
        OutlinedTextField(values.optString("edit_" + key, initial), {
            if (it.length <= 22) raw = values.put("edit_" + key, it).toString()
        }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(title + if (unit) "" else " (SOL)") })
    }
    if (error.isNotEmpty()) Note(error, Minus)
    Button(enabled = !busy, onClick = {
        val payload = JSONObject()
        if (!replay) payload.put("revision", values.getLong("revision"))
        for ((key,title) in fields) {
            val value = if (!values.has("edit_" + key)) values.optLong(key) else {
                val text = values.getString("edit_" + key).trim().replace(',', '.')
                if (!text.matches(Regex("[0-9]+([.][0-9]{1,9})?"))) null
                else runCatching { BigDecimal(text).movePointRight(if (key in units) 0 else 9).longValueExact() }.getOrNull()
            }
            if (value == null) {
                error = "Sprawdź pole „" + title + "”"
                return@Button
            }
            payload.put(key,value)
        }
        error = ""
        submit(payload)
    }) { Text(if (replay) "Uruchom symulację" else "Zapisz limity") }
}

@Composable
internal fun ModePanel(state: JSONObject, running: Boolean, change: (JSONObject) -> Unit) {
    val cfg = state.optJSONObject("config") ?: return
    val current = cfg.getString("mode")
    Panel {
        Pair2("Tryb wejść", current.uppercase(), Accent, true)
        Note("PAPER działa na USD. SHADOW dodatkowo sprawdza te same sygnały na wirtualnych portfelach SOL.")
        if (!running || !state.optBoolean("active")) Note("Brak aktywnego monitorowania SHADOW", Warning)
        Chips(listOf("PAPER", "SHADOW", "Pauza"), listOf("paper","shadow","paused").indexOf(current)) {
            val mode = listOf("paper","shadow","paused")[it]
            if (mode != current) {
                val payload = JSONObject().put("mode",mode)
                if (mode != "paused") payload.put("revision",state.getLong("revision"))
                change(payload)
            }
        }
        Note("Pauza blokuje nowe wejścia. Pozostaw bota włączonego do obsługi otwartych pozycji.")
        Note("LIVE zablokowany · brak podpisywania i wysyłania zleceń", Warning)
    }
}

@Composable
internal fun Readiness(state: JSONObject, running: Boolean, change: (JSONObject) -> Unit, back: () -> Unit) = Screen {
    item { BackHeader("Tryb handlu", back) }
    item { ModePanel(state, running, change) }
    item { Note("Czas testu SHADOW · " + state.optLong("seconds") / 3600 + " h") }
    items(state.optJSONArray("wallets").objects()) { w ->
        itemChecks(w, running)
    }
}

@Composable
private fun itemChecks(w: JSONObject, running: Boolean) = Panel {
    SectionTitle(w.label("arm"))
    val checks = w.getJSONObject("checks")
    for ((key,title) in listOf("week" to "7 dni", "sample" to "100 zamknięć", "profit" to "Dodatni wynik",
        "settled" to "Brak pozycji", "running" to "Aktywny SHADOW", "limits" to "Limity")) {
        val ok = checks.optBoolean(key) && (key != "running" || running)
        Pair2(title, if (ok) "OK" else "Brak", if (ok) Plus else Warning)
    }
}

@Composable
internal fun Strategies(state: JSONObject) {
    val wallets = state.optJSONArray("wallets").objects().sortedByDescending { it.optLong("net") }
    var arm by rememberSaveable { mutableStateOf<String?>(null) }
    val selected = wallets.find { it.label("arm") == arm }
    androidx.activity.compose.BackHandler(arm != null) { arm = null }
    Screen {
        if (selected == null) {
            item { Note("SHADOW · 0,1 SOL na strategię · ranking wg zrealizowanego wyniku netto") }
            if (wallets.isEmpty()) item { Note(state.problem()) }
            item { Curves(wallets) }
            items(wallets) { w -> Panel({ arm = w.label("arm") }) { WalletStats(w) } }
        } else {
            item { BackHeader(selected.label("arm")) { arm = null } }
            item { Panel {
                WalletStats(selected)
                Curves(listOf(selected))
                Pair2("Wolne", sol(selected.optLong("cash")))
                Pair2("Pominięte", selected.label("skipped"))
                Pair2("Predykcje ML", selected.label("predicted"))
                selected.num("accuracy")?.let { Pair2("Trafność", "%.1f%%".format(PL, it * 100)) }
                selected.num("mae")?.let { Pair2("Błąd bezwzględny", "%.2f pp".format(PL,it)) }
                if (selected.optInt("modeled") > 0) {
                    Pair2("Brutto", sol(selected.optLong("gross")))
                    Pair2("Koszty modelowane", sol(selected.optLong("expenses")))
                    Note("Rozliczono " + selected.label("modeled") + " transakcji z modelem kosztów")
                }
                selected.optJSONObject("position")?.let { p ->
                    Pair2("Otwarta",p.label("name"),Accent)
                    Pair2("Ostatnia wycena", sol(p.optLong("mark")))
                    if (p.optInt("failed") > 0) Note("Nieudane wyceny · " + p.label("failed"), Warning)
                    p.optJSONObject("costs")?.let { Costs(it) }
                }
            } }
            item { SectionTitle("Zamknięcia · ostatnie 100 w SHADOW") }
            items(state.optJSONArray("history").objects().filter { it.label("arm") == arm }) { t -> Panel {
                val net = t.getLong("proceeds") - t.getLong("cost")
                Pair2(t.label("name"),sol(net),tint(net.toDouble()),true)
                Note(t.label("reason") + " · " + ago((t.optDouble("closed") - t.optDouble("opened")).toLong()))
                Pair2("Wejście", sol(t.getLong("cost")))
                Pair2("Wyjście", sol(t.getLong("proceeds")))
                t.num("prediction")?.let { Pair2("ML / wynik", "%.2f%% / %.2f%%".format(PL,it,100.0*net/t.getLong("cost"))) }
                t.optJSONObject("costs")?.let { Costs(it) }
            } }
        }
    }
}

@Composable
private fun WalletStats(w: JSONObject) {
    Pair2(w.label("arm"), sol(w.getLong("net")), tint(w.getDouble("net")), true)
    Pair2("Kapitał", sol(w.getLong("equity")))
    Note("Wygrane " + w.label("wins") + " / " + w.label("n") + if (w.optInt("n") > 0)
        " · %.1f%%".format(PL, 100.0 * w.getInt("wins") / w.getInt("n")) else "")
    for (key in listOf("block","note")) if (!w.isNull(key) && w.optString(key).isNotBlank()) Note(w.label(key), Warning)
}

@Composable
private fun Costs(c: JSONObject) {
    for ((key,title) in listOf("gross" to "Brutto", "base" to "Sieć", "priority" to "Priorytet",
        "slip" to "Poślizg", "tips" to "Jito", "failed" to "Nieudane", "close" to "Zamknięcie",
        "total" to "Suma kosztów", "locked" to "Depozyt ATA poza kosztami")) {
        if (!c.isNull(key)) Pair2(title, sol(c.getLong(key)))
    }
}

@Composable
private fun Curves(wallets: List<JSONObject>) {
    val lines = wallets.map { w -> w.optJSONArray("curve")?.let { a -> List(a.length()) { a.getLong(it) } }.orEmpty() }
    val values = lines.flatten()
    if (lines.none { it.size > 1 }) { Note("Wykres pojawi się po pierwszej wycenie"); return }
    val low = values.min()
    val high = values.max()
    val palette = listOf(Accent,Plus,Warning,Minus)
    Note("SOL · kolejność transakcji · " + sol(low) + " – " + sol(high))
    Canvas(Modifier.fillMaxWidth().height(132.dp).padding(vertical=6.dp)) {
        lines.forEachIndexed { index, line ->
            fun point(i: Int) = Offset(size.width * i / (lines.maxOf { it.size } - 1),
                size.height * (1f - (line[i]-low).toFloat()/(high-low).coerceAtLeast(1)))
            for (i in 1 until line.size) drawLine(palette[index % 4], point(i-1), point(i), 2.dp.toPx())
        }
    }
    wallets.forEachIndexed { i,w -> Note("● " + w.label("arm"), palette[i % 4]) }
}

@Composable
internal fun Replay(activity: MainActivity, state: JSONObject) {
    val arms = state.optJSONArray("wallets").objects().map { it.label("arm") }.sorted()
    val scope = rememberCoroutineScope()
    var index by rememberSaveable { mutableStateOf(0) }
    var busy by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<JSONObject?>(null) }
    Screen {
        item { Panel {
            SectionTitle("Odtwórz historię PAPER")
            Note("Ostatnie 200 lokalnych zamknięć, bez importu. Limity symulacji są niezależne od SHADOW.")
            if (arms.isEmpty()) Note(state.problem()) else {
                if (!busy) Chips(arms, index) { result = null; index = it }
                AmountForm(JSONObject().put("balance",50000000).put("amount",5000000).put("reserve",20000000), true, busy) {
                    val options = it.put("arm", arms[index.coerceIn(arms.indices)])
                    busy = true
                    scope.launch {
                        result = python(activity,"replay", options.toString())
                        busy = false
                    }
                }
            }
        } }
        result?.let { r ->
            item { Panel {
                if (!r.optBoolean("ok")) Note(r.label("message"), Minus) else {
                    Pair2("Wynik netto",sol(r.getLong("net")),tint(r.getDouble("net")),true)
                    Pair2("Saldo",sol(r.getLong("balance")))
                    Pair2("Maks. spadek",sol(r.getLong("drawdown")))
                    Pair2("Wykonane / dostępne",r.label("executed") + " / " + r.label("total"))
                    Pair2("Wygrane", r.label("wins"))
                    if (r.optString("stop").isNotEmpty()) Note(r.label("stop"), Warning)
                    val balances = r.optJSONArray("history").objects().mapNotNull { if (it.isNull("balance")) null else it.getLong("balance") }
                    Curves(listOf(JSONObject().put("arm","Replay").put("curve",JSONArray(listOf(r.getLong("balance")-r.getLong("net")) + balances))))
                }
            } }
            items(r.optJSONArray("history").objects().asReversed()) { t ->
                Panel { Pair2(t.label("name"), if (t.has("skip")) t.label("skip") else sol(t.optLong("pnl"))) }
            }
        }
    }
}
