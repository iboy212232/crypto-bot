package pl.cryptobot

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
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
private fun limitLabels() = linkedMapOf(
    "amount" to bi("Kwota zakupu","Position size"), "reserve" to bi("Rezerwa","Reserve"), "daily" to bi("Dzienna strata","Daily loss limit"),
    "loss" to bi("Łączna strata","Total loss limit"), "drawdown" to bi("Spadek od szczytu","Maximum drawdown"), "position_loss" to bi("Strata na pozycji","Position loss limit"),
    "slip_bps" to bi("Poślizg (pb)","Slippage (bp)"), "max_cost_bps" to bi("Maksymalny koszt (pb)","Max cost (bp)"), "fee" to bi("Limit opłaty","Fee limit"),
    "cu" to bi("Limit jednostek CU","Compute units"), "tip" to "Jito tip", "ata" to bi("Utwórz ATA (0/1)","Create ATA (0/1)"),
    "close_fee" to bi("Zamknięcie konta","Account closing"), "delay_ms" to bi("Opóźnienie (ms)","Delay (ms)"), "failed" to bi("Nieudane próby (0–3)","Failed attempts (0–3)")
)
private val units = setOf("slip_bps","max_cost_bps","cu","ata","delay_ms","failed","cost_bps")

@Composable
internal fun AmountForm(config: JSONObject, replay: Boolean, busy: Boolean, submit: (JSONObject) -> Unit) {
    val fields = if (replay) linkedMapOf("balance" to bi("Kapitał","Capital"), "amount" to bi("Kwota zakupu","Position size"),
        "reserve" to bi("Rezerwa","Reserve"), "cost_bps" to bi("Koszt (pb)","Cost (bp)")) else limitLabels()
    var raw by rememberSaveable { mutableStateOf(config.toString()) }
    val values = JSONObject(raw)
    var error by rememberSaveable { mutableStateOf("") }
    fields.forEach { (key,title) ->
        val unit = key in units
        val initial = if (unit) values.optLong(key).toString() else sol(values.optLong(key)).removeSuffix(" SOL")
        if(!replay && (key=="amount" || key=="slip_bps")) {
            Spacer(Modifier.height(12.dp))
            SectionTitle(if(key=="amount") bi("Ryzyko","Risk") else bi("Wykonanie","Execution"))
        }
        val text=values.optString("edit_"+key,initial)
        Row(Modifier.fillMaxWidth().padding(vertical=7.dp),horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(title,fontSize=14.compactSp)
                val hint=when(key) {
                    "amount" -> bi("Na pozycję","Per entry")
                    "reserve" -> bi("Poza obrotem","Never traded")
                    "daily" -> bi("Limit na dzień","Daily limit")
                    "loss" -> bi("Od kapitału startowego","From initial capital")
                    "drawdown" -> bi("Od maksimum salda","From peak equity")
                    "position_loss" -> bi("Na jedną pozycję","Per position")
                    "delay_ms" -> bi("Symulacja SHADOW","Simulated latency")
                    "ata" -> bi("Depozyt na konto","Account deposit")
                    "slip_bps","max_cost_bps","cost_bps" -> "100 bp = 1%"
                    else -> ""
                }
                if(hint.isNotEmpty()) Note(hint)
            }
            if(key=="ata") Switch(text=="1",{ raw=values.put("edit_"+key,if(it) "1" else "0").toString() })
            else BasicTextField(text,{
                if(it.length<=22) raw=values.put("edit_"+key,it).toString()
            },modifier=Modifier.width(140.dp).background(Raised,RoundedCornerShape(10.dp)),
                textStyle=TextStyle(color=Ink,fontSize=13.compactSp,fontFamily=FontFamily.Monospace,textAlign=TextAlign.End),
                singleLine=true,cursorBrush=SolidColor(Accent),
                keyboardOptions=KeyboardOptions(keyboardType=if(unit) KeyboardType.Number else KeyboardType.Decimal),
                decorationBox={ input ->
                    Row(Modifier.heightIn(min=46.dp).padding(horizontal=10.dp),verticalAlignment=Alignment.CenterVertically) {
                        Box(Modifier.weight(1f)) { input() }
                        if(!unit) Note(" SOL")
                    }
                })
        }
        HorizontalDivider(color=Line)
    }
    if(!replay) TextButton(onClick={raw=config.toString(); error=""}) { Text(bi("Przywróć zapisane wartości","Reset to saved values")) }
    if (error.isNotEmpty()) Note(error, Minus)
    Button(modifier=Modifier.fillMaxWidth(),enabled = !busy, onClick = {
        val payload = JSONObject()
        if (!replay) payload.put("revision", values.getLong("revision"))
        for ((key,title) in fields) {
            val value = if (!values.has("edit_" + key)) values.optLong(key) else {
                parseAmount(values.getString("edit_" + key), key in units)
            }
            if (value == null) {
                error = "Sprawdź pole „" + title + "”"
                return@Button
            }
            payload.put(key,value)
        }
        error = ""
        submit(payload)
    }) { Text(if (replay) bi("Uruchom symulację","Run simulation") else bi("Zapisz limity","Save limits")) }
}

@Composable
internal fun ModePanel(state: JSONObject, running: Boolean, change: (JSONObject) -> Unit) {
    val cfg = state.optJSONObject("config") ?: return
    val current = cfg.getString("mode")
    Panel {
        Pair2(bi("Tryb wejść","Entry mode"), current.uppercase(), Accent, true)
        Note(bi("PAPER działa na USD. SHADOW dodatkowo sprawdza te same sygnały na wirtualnych portfelach SOL.","PAPER uses USD. SHADOW also tests the same signals on simulated SOL wallets."))
        if (!running || !state.optBoolean("active")) Note(bi("Brak aktywnego monitorowania SHADOW","SHADOW monitoring inactive"), Warning)
        Chips(listOf("PAPER", "SHADOW", bi("Pauza","Pause")), listOf("paper","shadow","paused").indexOf(current)) {
            val mode = listOf("paper","shadow","paused")[it]
            if (mode != current) {
                val payload = JSONObject().put("mode",mode)
                if (mode != "paused") payload.put("revision",state.getLong("revision"))
                change(payload)
            }
        }
        Note(bi("Pauza blokuje nowe wejścia. Pozostaw bota włączonego do obsługi otwartych pozycji.","Pause blocks new entries. Keep the bot running to manage open positions."))
        HorizontalDivider(Modifier.padding(vertical=8.dp),color=Line)
        Pair2("LIVE",bi("Blokada","Locked"),Warning,true)
        Note(bi("LIVE zablokowany · brak podpisywania i wysyłania zleceń","LIVE locked · no signing or submitting orders"), Warning)
    }
}

@Composable
internal fun Readiness(state: JSONObject, running: Boolean, change: (JSONObject) -> Unit, back: () -> Unit) = Screen {
    item { BackHeader(bi("Tryb handlu","Trading mode"), back) }
    item { ModePanel(state, running, change) }
    item { Note(bi("Czas testu SHADOW · ","SHADOW time · ") + state.optLong("seconds") / 3600 + " h") }
    items(state.optJSONArray("wallets").objects()) { w ->
        ReadinessCard(w, running)
    }
}

@Composable
private fun ReadinessCard(w: JSONObject, running: Boolean) = Panel {
    val checks = w.getJSONObject("checks")
    val passed=listOf("week","sample","profit","settled","running","limits").count {
        checks.optBoolean(it) && (it!="running" || running)
    }
    Pair2(w.label("arm"),"$passed / 8",Accent,true)
    LinearProgressIndicator(progress={passed/8f},modifier=Modifier.fillMaxWidth().padding(vertical=10.dp))
    for ((key,title) in listOf("week" to bi("7 dni","7 days"), "sample" to bi("100 zamknięć","100 closed trades"), "profit" to bi("Dodatni wynik","Positive net profit"),
        "settled" to bi("Brak pozycji","No open positions"), "running" to bi("Aktywny SHADOW","SHADOW active"), "limits" to bi("Limity","Limits"))) {
        val ok = checks.optBoolean(key) && (key != "running" || running)
        Pair2(title, if (ok) "OK" else bi("Niespełnione","Pending"), if (ok) Plus else Warning)
    }
    Pair2(bi("Portfel rzeczywisty","Real wallet"),bi("Blokada","Locked"),Warning)
    Pair2(bi("Podpis transakcji","Signing"),bi("Blokada","Locked"),Warning)
}

@Composable
internal fun Strategies(activity:MainActivity,state: JSONObject) {
    val wallets = state.optJSONArray("wallets").objects().sortedByDescending { it.optLong("net") }
    var arm by rememberSaveable { mutableStateOf<String?>(null) }
    val selected = wallets.find { it.label("arm") == arm }
    androidx.activity.compose.BackHandler(arm != null) { arm = null }
    Screen {
        if (selected == null) {
            item { Note(bi("SHADOW · 0,1 SOL na strategię · ranking wg zrealizowanego wyniku netto","SHADOW · 0.1 SOL per strategy · ranked by realized net PnL")) }
            item { StrategySwitches(activity) }
            if (wallets.isEmpty()) item { Note(state.problem()) }
            item { Panel { SectionTitle(bi("Kapitał według strategii","Equity by strategy"));Curves(wallets) } }
            items(wallets) { w -> Panel({ arm = w.label("arm") }) {
                Note("#"+(wallets.indexOf(w)+1), Accent)
                WalletStats(w)
            } }
        } else {
            item { BackHeader(selected.label("arm")) { arm = null } }
            item { Panel {
                WalletStats(selected)
                Curves(listOf(selected))
                Pair2(bi("Wolne","Available"), sol(selected.optLong("cash")))
                Pair2(bi("Pominięte","Skipped"), selected.label("skipped"))
                Pair2(bi("Predykcje ML","ML predictions"), selected.label("predicted"))
                selected.num("accuracy")?.let { Pair2(bi("Trafność","Accuracy"), "%.1f%%".format(displayLocale, it * 100)) }
                selected.num("mae")?.let { Pair2(bi("Błąd bezwzględny","Mean absolute error"), "%.2f pp".format(displayLocale,it)) }
                if (selected.optInt("modeled") > 0) {
                    Pair2(bi("Brutto","Gross"), sol(selected.optLong("gross")))
                    Pair2(bi("Koszty modelowane","Modeled costs"), sol(selected.optLong("expenses")))
                    Note(bi("Rozliczono ","Cost model applied to ") + selected.label("modeled") + bi(" transakcji"," trades"))
                }
                selected.optJSONObject("position")?.let { p ->
                    Pair2(bi("Otwarta","Open"),p.label("name"),Accent)
                    Pair2(bi("Ostatnia wycena","Last quote"), sol(p.optLong("mark")))
                    if (p.optInt("failed") > 0) Note("Nieudane wyceny · " + p.label("failed"), Warning)
                    p.optJSONObject("costs")?.let { Costs(it) }
                }
            } }
            item { Performance(activity,onlyArm=selected.label("arm")) }
            item { SectionTitle(bi("Zamknięcia · ostatnie 100 w SHADOW","Latest 100 SHADOW closes")) }
            items(state.optJSONArray("history").objects().filter { it.label("arm") == arm }) { t -> Panel {
                val net = t.getLong("proceeds") - t.getLong("cost")
                Pair2(t.label("name"),sol(net),tint(net.toDouble()),true)
                Note(t.label("reason") + " · " + ago((t.optDouble("closed") - t.optDouble("opened")).toLong()))
                Pair2(bi("Wejście","Entry"), sol(t.getLong("cost")))
                Pair2(bi("Wyjście","Exit"), sol(t.getLong("proceeds")))
                t.num("prediction")?.let { Pair2("ML / wynik", "%.2f%% / %.2f%%".format(displayLocale,it,100.0*net/t.getLong("cost"))) }
                t.optJSONObject("costs")?.let { Costs(it) }
            } }
        }
    }
}

@Composable
private fun WalletStats(w: JSONObject) {
    Pair2(w.label("arm"), sol(w.getLong("net")), tint(w.getDouble("net")), true)
    Pair2(bi("Kapitał","Capital"), sol(w.getLong("equity")))
    Note(bi("Wygrane ","Wins ") + w.label("wins") + " / " + w.label("n") + if (w.optInt("n") > 0)
        " · %.1f%%".format(displayLocale, 100.0 * w.getInt("wins") / w.getInt("n")) else "")
    for (key in listOf("block","note")) if (!w.isNull(key) && w.optString(key).isNotBlank()) Note(w.label(key), Warning)
}

@Composable
internal fun Costs(c: JSONObject) {
    for ((key,title) in listOf("gross" to bi("Brutto","Gross"), "base" to bi("Sieć","Network"), "priority" to bi("Priorytet","Priority"),
        "slip" to bi("Poślizg","Slippage"), "tips" to "Jito", "failed" to bi("Nieudane","Failed"), "close" to bi("Zamknięcie","Close"),
        "total" to bi("Suma kosztów","Total costs"), "locked" to bi("Depozyt ATA poza kosztami","Locked ATA excluded"))) {
        if (!c.isNull(key)) Pair2(title, sol(c.getLong(key)))
    }
}

@Composable
private fun Curves(wallets: List<JSONObject>) {
    val lines = wallets.map { w -> w.optJSONArray("curve")?.let { a -> List(a.length()) { a.getLong(it) } }.orEmpty() }
    val values = lines.flatten()
    if (lines.none { it.size > 1 }) { Note(bi("Wykres pojawi się po pierwszej wycenie","Waiting for the first quote")); return }
    val low = values.min()
    val high = values.max()
    val palette = listOf(Accent,Plus,Warning,Minus)
    Note(bi("SOL · kolejność transakcji · ","SOL · trade sequence · ") + sol(low) + " – " + sol(high))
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
    var period by rememberSaveable { mutableIntStateOf(3) }
    val prefs=MainActivity.prefs(activity)
    var saved by remember { mutableStateOf(JSONArray(prefs.getString("runs","[]") ?: "[]")) }
    Screen {
        item { Panel {
            SectionTitle(bi("Odtwórz historię PAPER","Replay PAPER history"))
            Note(bi("Ostatnie 200 lokalnych zamknięć, bez importu. Limity symulacji są niezależne od SHADOW.","Latest 200 local closes, excluding imports. Simulation limits are independent of SHADOW."))
            if (arms.isEmpty()) Note(state.problem()) else {
                if (!busy) Chips(listOf("24h","7d","30d",bi("Wszystko","All")),period) { period=it;result=null }
                if (!busy) Chips(arms, index) { result = null; index = it }
                AmountForm(JSONObject().put("balance",50000000).put("amount",5000000).put("reserve",20000000), true, busy) {
                    val options = it.put("arm", arms[index.coerceIn(arms.indices)]).put("days",listOf(1,7,30,0)[period])
                    busy = true
                    scope.launch {
                        result = python(activity,"replay", options.toString())
                        busy = false
                    }
                }
            }
        } }
        if(saved.length()>0) item { Panel {
            SectionTitle(bi("Porównaj zapisane wyniki","Compare saved runs"))
            saved.objects().forEach { r ->
                LineItem(r.label("arm"),r.label("days").replace(Regex("^0$"),"ALL")+" · "+r.label("bps")+" bp · "+r.label("executed")+" tx",
                    sol(r.optLong("net")),tint(r.optDouble("net")))
            }
        } }
        result?.let { r ->
            item { Panel {
                if (!r.optBoolean("ok")) Note(r.label("message"), Minus) else {
                    Pair2(bi("Wynik netto","Net PnL"),sol(r.getLong("net")),tint(r.getDouble("net")),true)
                    Pair2(bi("Saldo","Balance"),sol(r.getLong("balance")))
                    Pair2(bi("Modelowane opłaty","Modeled costs"),sol(r.optLong("costs")))
                    Pair2(bi("Wynik bez kosztów","Zero-cost replay"),sol(r.optLong("baseline")))
                    Note(r.label("arm")+" · "+sol(r.optLong("amount"))+" · "+r.label("bps")+" bp")
                    Note(bi("Symulacja na zamknięciach PAPER. Wynik nie jest prognozą.","Replay of PAPER closes. Results are not a forecast."))
                    OutlinedButton(enabled=r.optInt("total")>0,onClick={
                        val entry=JSONObject(r.toString()).apply { remove("history");put("at",System.currentTimeMillis()) }
                        val next=JSONArray().put(entry)
                        saved.objects().take(9).forEach { next.put(it) }
                        prefs.edit().putString("runs",next.toString()).apply()
                        saved=next
                    }) { Text(bi("Zapisz wynik","Save run")) }
                    Pair2(bi("Maks. spadek","Max drawdown"),sol(r.getLong("drawdown")))
                    Pair2(bi("Wykonane / dostępne","Executed / available"),r.label("executed") + " / " + r.label("total"))
                    Pair2(bi("Wygrane","Wins"), r.label("wins"))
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
