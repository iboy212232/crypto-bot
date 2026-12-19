package pl.cryptobot

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import java.text.SimpleDateFormat
import java.util.Date
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

private fun day(ts: Double) = SimpleDateFormat(shortDate+" HH:mm", displayLocale).format(Date((ts * 1000).toLong()))
private fun usd(v: Double) = "%.2f $".format(displayLocale, v)

/** Wartość, zmiana w wybranym okresie i wykres z punktów [ts, usd]. */
@Composable
internal fun ValueChart(points: JSONArray) {
    var range by rememberSaveable { mutableStateOf(1) }
    val from = System.currentTimeMillis() / 1000.0 - listOf(1, 7, 30, 100000)[range] * 86400
    val all = (0 until points.length()).map { points.getJSONArray(it) }
    val shown = JSONArray()
    // wartość sprzed okresu jako punkt startowy, inaczej krótki okres wyglądałby na pusty
    all.lastOrNull { it.getDouble(0) < from }?.let { shown.put(JSONArray().put(from).put(it.getDouble(1))) }
    all.filter { it.getDouble(0) >= from }.forEach { shown.put(it) }
    Column {
        if (shown.length() > 1) {
            val start = shown.getJSONArray(0).getDouble(1)
            val end = shown.getJSONArray(shown.length() - 1).getDouble(1)
            if (start > 0) Note(bi("%+.1f%% w tym okresie","%+.1f%% over this period").format(displayLocale, (end / start - 1) * 100), tint(end - start))
        }
        PriceChart(shown, emptyList(), emptyList(), ::day)
        Segments(listOf("24H","7D","30D",bi("Wszystko","All")), range) { range = it }
    }
}

@Composable
internal fun PortfolioScreen(activity: MainActivity, history: () -> Unit, open: (String) -> Unit) {
    var data by remember { mutableStateOf<JSONObject?>(null) }
    LaunchedEffect(Unit) { data = python(activity, "portfolio") }
    val d = data
    Screen {
        if (d == null) item { Note(bi("Wczytywanie…","Loading…")) }
        else if (d.has("error")) item { Note("Nie można wczytać: ${d.getString("error")}", Minus) }
        else {
            item {
                Panel {
                    Pair2(d.getString("name"), "PAPER", Accent, true)
                    Note("ID: ${d.getString("id")}, portfel symulowany")
                    val total = usd(d.getDouble("total_usd"))
                    val sol = d.num("sol")
                    Text(
                        amountInWallet(d,d.getDouble("total_usd")),
                        fontSize = 31.compactSp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace,
                    )
                    if (sol != null) Note(if(LocalDisplay.current.solar) "≈ $total" else "≈ %.4f SOL".format(displayLocale,sol))
                }
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
                    Button(onClick = { open("deposit") }, modifier = Modifier.weight(1f)) { Text(bi("Dopłać","Top up")) }
                    OutlinedButton(onClick = history, modifier = Modifier.weight(1f)) { Text(bi("Historia","History")) }
                }
            }
            val operations = d.getJSONArray("operations").objects()
            item {
                // Portfel zawsze zawiera wpłatę startową.
                if (operations.size <= 1) {
                    Panel {
                        SectionTitle(bi("Historia wartości","Equity history"))
                        Note(bi("Wykres pojawi się po pierwszych operacjach portfela.","The chart will appear after the first wallet operations."))
                    }
                } else {
                    Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                        SectionTitle(bi("Historia wartości","Equity history"))
                        ValueChart(d.getJSONArray("points"))
                    }
                }
            }
            item {
                Panel {
                    val available = d.getDouble("cash_usd")
                    d.num("closed_pnl")?.let { Pair2(bi("Zamknięte · lokalna historia","Realized · local history"),money(it),tint(it)) }
                    d.num("open_pnl")?.let { Pair2(bi("Niezrealizowany wynik","Unrealized PnL"),money(it),tint(it)) }
                    Pair2(bi("Dostępne środki","Available"), usd(available), Ink, bold = true)
                    Pair2(bi("W pozycjach","In positions"), usd(d.getDouble("total_usd") - available), Ink)
                }
            }
            item { Performance(activity) }
            item { SectionTitle(bi("Zawartość","Holdings")) }
            items(d.getJSONArray("holdings").objects()) { h ->
                Panel(if (h.has("open")) ({ open(h.getString("open")) }) else null) {
                    Pair2(h.getString("name"), usd(h.getDouble("usd")))
                    h.num("qty")?.let { Note("%.4g szt.".format(displayLocale, it)) }
                }
            }
            item { SectionTitle(bi("Ostatnie operacje","Recent activity")) }
            if (operations.isEmpty()) item { Panel { Note(bi("Brak operacji portfela.","No wallet activity.")) } }
            items(operations) { o ->
                Panel(if (o.has("open")) ({ open(o.getString("open")) }) else null) {
                    val amount = o.getDouble("usd")
                    Pair2(o.getString("title"), money(amount), if (amount < 0) Ink else Plus)
                    Note(day(o.getDouble("ts")))
                }
            }
        }
    }
}

@Composable
internal fun DepositScreen(activity: MainActivity, back: () -> Unit) {
    var amount by rememberSaveable { mutableStateOf("100") }
    var note by rememberSaveable { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var cash by remember { mutableStateOf<Double?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { cash = python(activity, "portfolio").num("cash_usd") }
    BackHeader(bi("Dopłata","Deposit"), back)
    Screen {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                cash?.let { Panel { Pair2(bi("Wolne środki","Free balance"), usd(it), bold = true) } }
                OutlinedTextField(amount, { amount = it }, label = { Text(bi("Kwota dopłaty (USD)","Deposit amount (USD)")) }, singleLine = true,
                    supportingText = { Text(bi("To udawane pieniądze w trybie papierowym.","Virtual funds for PAPER only.")) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.fillMaxWidth())
                OutlinedTextField(note, { note = it }, label = { Text(bi("Notatka (opcjonalnie)","Note (optional)")) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                error?.let { Note(it, Minus) }
                Button(enabled = !busy, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                    busy = true
                    scope.launch {
                        val result = python(activity, "deposit", amount, note)
                        busy = false
                        if (result.optBoolean("ok")) back() else error = result.optString("message")
                    }
                }) { Text(bi("Dopłać","Top up")) }
            }
        }
    }
}

@Composable
internal fun WatchListScreen(activity: MainActivity, state: JSONObject?, portfolio: () -> Unit, open: (String) -> Unit) {
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var address by rememberSaveable { mutableStateOf("") }
    var name by rememberSaveable { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { data = python(activity, "watch_list") }
    Screen {
        item {
            Panel(portfolio) {
                Pair2("${state?.optString("wallet_name") ?: "Demo"} · PAPER", state?.let { "${usd(it.getDouble("equity_usd"))} ›" } ?: "›")
                Note(bi("domyślny","default"))
            }
        }
        val wallets = data?.optJSONArray("wallets").objects()
        when {
            data == null -> item { Panel { Note(bi("Wczytywanie zapisanych adresów…","Loading saved addresses…")) } }
            data?.has("error") == true -> item { Panel { Note(data?.optString("error").orEmpty(), Minus) } }
            wallets.isEmpty() -> item { Panel { Note(bi("Nie ma jeszcze obserwowanych adresów.","No watched addresses yet.")) } }
        }
        items(wallets) { w ->
            Panel({ open(w.getString("address")) }) {
                Pair2(w.getString("name"), w.num("usd")?.let { "${usd(it)} ›" } ?: "›", bold = true)
                Note(w.getString("address").let { "${it.take(4)}…${it.takeLast(4)}" })
            }
        }
        item {
            Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                Note(bi("Dodaj prawdziwy portfel do podglądu","Watch a public wallet"))
                Note(bi("Wystarczy adres publiczny. Apka tylko czyta saldo, nie może nic wysłać. Nie wpisuj klucza ani frazy seed.","Public address only. Read-only access. Never enter private keys or a seed phrase."))
                OutlinedTextField(address, { address = it }, label = { Text(bi("Adres publiczny","Public address")) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(name, { name = it }, label = { Text(bi("Nazwa","Name")) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                error?.let { Note(it, Minus) }
                Button(modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                    scope.launch {
                        val result = python(activity, "watch_add", address, name)
                        if (result.optBoolean("ok")) open(address.trim()) else error = result.optString("message")
                    }
                }) { Text(bi("Dodaj portfel","Add wallet")) }
            }
        }
    }
}

@Composable
internal fun WatchScreen(activity: MainActivity, address: String, back: () -> Unit) {
    var data by remember(address) { mutableStateOf<JSONObject?>(null) }
    var busy by remember { mutableStateOf(true) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(address) {
        data = python(activity, "watch_view", address, "0")
        busy = false
    }
    val d = data
    BackHeader(d?.optString("name").orEmpty().ifEmpty { bi("Podgląd","Watch") }, back)
    Screen {
        if (d == null) item { Note(bi("Czytam saldo…","Loading balance…")) }
        else if (d.has("error") && !d.has("holdings")) item { Note(d.optString("error"), Minus) }
        else {
            if (!d.isNull("error")) item { Note("Nie udało się odświeżyć: ${d.getString("error")}", Minus) }
            item {
                Panel {
                    Note("${address.take(4)}…${address.takeLast(4)}")
                    Text(d.num("total_usd")?.let(::usd) ?: "brak danych", fontSize = 32.compactSp, fontWeight = FontWeight.Bold)
                }
            }
            item {
                Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                    ValueChart(d.getJSONArray("points"))
                    Note("Wykres zbiera się od dnia dodania adresu, przy otwarciu i odświeżeniu.")
                }
            }
            items(d.getJSONArray("holdings").objects()) { h ->
                Panel {
                    Pair2(h.getString("name"), h.num("usd")?.let(::usd) ?: "bez wyceny")
                    Note("%.4g szt.".format(displayLocale, h.getDouble("qty")))
                }
            }
            if (d.getInt("rest_n") > 0) item {
                Panel {
                    Pair2("Pozostałe (${d.getInt("rest_n")})", usd(d.getDouble("rest_usd")))
                    Note("bez wyceny lub poniżej 5 $")
                }
            }
        }
        item {
            OutlinedButton(enabled = !busy, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                busy = true
                scope.launch {
                    data = python(activity, "watch_view", address, "1")
                    busy = false
                }
            }) { Text(if (busy) bi("Odświeżam…","Refreshing…") else bi("Odśwież teraz","Refresh now")) }
        }
        item {
            TextButton(onClick = {
                scope.launch {
                    python(activity, "watch_remove", address)
                    back()
                }
            }, modifier = Modifier.fillMaxWidth()) { Text(bi("Usuń z podglądu","Remove from watchlist"), color = Minus) }
        }
    }
}
