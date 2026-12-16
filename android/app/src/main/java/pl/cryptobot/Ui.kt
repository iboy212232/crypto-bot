package pl.cryptobot

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.os.PowerManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import com.chaquo.python.Python
import java.io.File
import java.io.RandomAccessFile
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

internal val Bg = Color(0xFF0E1116)
internal val CardBg = Color(0xFF171C24)
internal val Line = Color(0xFF262E3A)
internal val Ink = Color(0xFFEEF2F7)
internal val Muted = Color(0xFF9AA6B6)
internal val Accent = Color(0xFF8AB4FF)
internal val AccentBg = Color(0xFF223252)
internal val Plus = Color(0xFF6FD3A8)
internal val Minus = Color(0xFFFFAB70)

private enum class Tab(val label: String, val icon: String) {
    START("Start", "M4 11l8-7 8 7v9h-5v-6H9v6H4z"),
    TRADES("Transakcje", "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"),
    LOG("Log", "M5 7l5 5-5 5M12 17h7"),
    SETTINGS("Ustawienia", "M4 7h10M18 7h2M4 17h4M12 17h8M14 7a2 2 0 1 0 4 0a2 2 0 1 0-4 0M8 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0"),
}

private class Snapshot(val running: Boolean, val data: JSONObject?, val error: String?, val log: List<String>)

@Composable
fun App(activity: MainActivity) {
    var tab by rememberSaveable { mutableStateOf(Tab.START) }
    // "pos:<id>" albo "trade:<id>"; null = zakładka
    var detail by rememberSaveable { mutableStateOf<String?>(null) }
    // zakładka w Transakcjach: 0 portfel, 1 historia, 2 podgląd
    var section by rememberSaveable { mutableStateOf(1) }
    BackHandler(detail != null) { detail = null }
    var snap by remember { mutableStateOf(Snapshot(false, null, null, emptyList())) }
    // kreator sam się otwiera, dopóki bot nie jest skonfigurowany
    var offeredSetup by rememberSaveable { mutableStateOf(false) }
    if (!offeredSetup && snap.data?.optBoolean("configured", true) == false) {
        offeredSetup = true
        detail = "setup"
    }
    val owner = LocalLifecycleOwner.current
    // odświeżamy tylko, gdy ekran jest widoczny
    LaunchedEffect(owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                val running = BotService.running
                snap = withContext(Dispatchers.IO) {
                    val log = logTail(File(activity.filesDir, "bot.log"))
                    try {
                        BotService.startPython(activity)
                        val json = Python.getInstance().getModule("android_api")
                            .callAttr("state", activity.filesDir.absolutePath).toString()
                        Snapshot(running, JSONObject(json), null, log)
                    } catch (e: Exception) {
                        Snapshot(running, snap.data, e.message, log)
                    }
                }
                delay(3000)
            }
        }
    }
    // samouczek: raz po skonfigurowaniu, potem tylko na życzenie z Ustawień
    var tour by rememberSaveable {
        mutableStateOf(if (MainActivity.prefs(activity).getBoolean("tour_done", false)) -1 else 0)
    }
    val touring = tour >= 0 && detail == null && snap.data?.optBoolean("configured") == true
    if (touring) tab = TOUR[tour].first
    fun endTour() {
        MainActivity.prefs(activity).edit().putBoolean("tour_done", true).apply()
        tour = -1
        tab = Tab.START
    }
    BackHandler(touring) { endTour() }
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = Accent, onPrimary = Bg, background = Bg, onBackground = Ink,
            surface = Bg, onSurface = Ink, onSurfaceVariant = Muted, outline = Line,
        )
    ) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.safeDrawingPadding(), horizontalAlignment = Alignment.CenterHorizontally) {
                Box(Modifier.weight(1f).widthIn(max = 600.dp).fillMaxWidth()) {
                Column(Modifier.fillMaxSize()) {
                    val d = detail
                    if (d == null) Header(if (tab == Tab.START) "CryptoBot" else tab.label)
                    snap.error?.let { Note("Nie można odczytać danych: $it", Minus) }
                    if (d != null) {
                        val id = d.substringAfter(':')
                        when (d.substringBefore(':')) {
                            "pos" -> PositionScreen(activity, snap.data, id) { detail = null }
                            "trade" -> TradeScreen(activity, id) { detail = null }
                            "setup" -> SetupWizard(activity) { detail = null }
                            "config" -> ConfigScreen(activity) { detail = null }
                            "keys" -> KeysScreen(activity) { detail = null }
                            "ai" -> AiScreen(activity) { detail = null }
                            "export" -> ExportScreen(activity) { detail = null }
                            "import" -> ImportScreen(activity) { detail = null }
                            "model" -> ModelScreen(activity, { detail = null }) { detail = it }
                            "deposit" -> DepositScreen(activity) { detail = null }
                            "watch" -> WatchScreen(activity, id) { detail = null }
                        }
                    } else when (tab) {
                        Tab.START -> StartScreen(activity, snap, { tab = Tab.TRADES; section = 0 }) { detail = "pos:$it" }
                        Tab.TRADES -> Column {
                            SectionTabs(section) { section = it }
                            when (section) {
                                0 -> PortfolioScreen(activity, { section = 1 }) { detail = it }
                                1 -> TradesScreen(snap.data) { detail = "trade:$it" }
                                2 -> WatchListScreen(activity, snap.data, { section = 0 }) { detail = "watch:$it" }
                                3 -> ShadowScreen(activity)
                            }
                        }
                        Tab.LOG -> LogScreen(activity, snap.log)
                        Tab.SETTINGS -> SettingsScreen(activity, snap.data) { if (it == "tour") tour = 0 else detail = it }
                    }
                }
                if (touring) TourCard(tour, ::endTour) { if (tour < TOUR.lastIndex) tour++ else endTour() }
                }
                if (detail != "setup") NavBar(tab) { tab = it; detail = null }
            }
        }
    }
}

private val TOUR = listOf(
    Triple(Tab.START, "Start", "Tu widać, czy bot działa, dzisiejszy wynik i otwarte pozycje. Przyciskiem na dole go zatrzymasz. Zatrzymany bot nie pilnuje pozycji."),
    Triple(Tab.TRADES, "Transakcje", "Historia zamkniętych transakcji, portfel demo i podgląd prawdziwych adresów. Dotknij transakcji, żeby zobaczyć wykres."),
    Triple(Tab.LOG, "Log", "Co bot robi w tej chwili. Gdy coś nie działa, przefiltruj błędy albo udostępnij log."),
    Triple(Tab.SETTINGS, "Ustawienia", "Kwoty, filtry, klucze i doradca AI. Po zmianie konfiguracji bot się restartuje."),
    Triple(Tab.SETTINGS, "Dane i model", "W Ustawieniach wyeksportujesz dane do pliku lub je wczytasz. Model ML na początku tylko obserwuje, włączasz go ręcznie."),
)

@Composable
private fun BoxScope.TourCard(step: Int, skip: () -> Unit, next: () -> Unit) {
    // przyciemnienie łapie dotknięcia, żeby nie klikać w ekran pod spodem
    Box(Modifier.matchParentSize().background(Color(0xB3000000)).clickable(remember { MutableInteractionSource() }, null) {})
    Column(Modifier.align(Alignment.BottomCenter).padding(16.dp)) {
        Panel {
            Note("Krok ${step + 1} z ${TOUR.size}")
            Text(TOUR[step].second, fontSize = 20.sp, fontWeight = FontWeight.Bold)
            Text(TOUR[step].third, modifier = Modifier.padding(vertical = 8.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton(onClick = skip) { Text("Pomiń") }
                Button(onClick = next) { Text(if (step == TOUR.lastIndex) "Gotowe" else "Dalej") }
            }
        }
    }
}

@Composable
private fun Header(title: String) {
    Row(Modifier.fillMaxWidth().padding(20.dp, 20.dp, 20.dp, 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, fontSize = 22.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
        Text(
            "Papier", color = Accent, fontSize = 13.sp, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.clip(RoundedCornerShape(12.dp)).background(AccentBg).padding(12.dp, 6.dp),
        )
    }
}

@Composable
private fun NavBar(current: Tab, select: (Tab) -> Unit) {
    Row(Modifier.fillMaxWidth().background(CardBg).padding(4.dp, 8.dp)) {
        Tab.entries.forEach { t ->
            val on = t == current
            val color = if (on) Accent else Muted
            val path = remember(t) { PathParser().parsePathString(t.icon).toPath() }
            Column(
                Modifier.weight(1f).heightIn(min = 48.dp).clickable { select(t) },
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Box(Modifier.clip(RoundedCornerShape(14.dp)).background(if (on) AccentBg else Color.Transparent).padding(18.dp, 3.dp)) {
                    Canvas(Modifier.size(22.dp)) {
                        scale(size.width / 24f, pivot = androidx.compose.ui.geometry.Offset.Zero) {
                            drawPath(path, color, style = Stroke(1.8f, cap = StrokeCap.Round, join = StrokeJoin.Round))
                        }
                    }
                }
                Text(t.label, fontSize = 12.sp, color = color, fontWeight = if (on) FontWeight.SemiBold else FontWeight.Normal)
            }
        }
    }
}

@Composable
internal fun Panel(onClick: (() -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) {
    val shape = RoundedCornerShape(16.dp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(CardBg).border(1.dp, Line, shape)
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(16.dp, 12.dp),
        content = content,
    )
}

@Composable
internal fun Pair2(left: String, right: String, rightColor: Color = Muted, bold: Boolean = false) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(left, fontWeight = if (bold) FontWeight.SemiBold else FontWeight.Normal, modifier = Modifier.weight(1f))
        Text(right, color = rightColor, fontWeight = if (bold) FontWeight.Bold else FontWeight.Normal)
    }
}

@Composable
internal fun Note(text: String, color: Color = Muted) = Text(text, color = color, fontSize = 13.sp)

@Composable
internal fun Screen(content: androidx.compose.foundation.lazy.LazyListScope.() -> Unit) {
    LazyColumn(
        Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp, 4.dp, 16.dp, 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp), content = content,
    )
}

@Composable
internal fun Chips(options: List<String>, selected: Int, select: (Int) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEachIndexed { i, label ->
            FilterChip(selected = i == selected, onClick = { select(i) }, label = { Text(label) })
        }
    }
}

@Composable
private fun StartScreen(activity: MainActivity, snap: Snapshot, openTrades: () -> Unit, openPosition: (String) -> Unit) = Screen {
    val d = snap.data
    val positions = d?.getJSONArray("positions").objects()
    item {
        Panel {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(10.dp).clip(RoundedCornerShape(5.dp)).background(if (snap.running) Plus else Minus))
                Spacer(Modifier.width(8.dp))
                Text(if (snap.running) "Bot działa" else "Bot zatrzymany", fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                if (d != null && !d.isNull("state_age")) Note("obieg ${ago(d.getLong("state_age"))} temu")
            }
        }
    }
    if (!snap.running && positions.isNotEmpty()) item {
        Panel {
            Text("Otwarte pozycje: ${positions.size}", color = Minus, fontWeight = FontWeight.SemiBold)
            Note("Gdy bot stoi, nikt ich nie pilnuje ani nie zamyka.")
        }
    }
    if (d != null) {
        item {
            Panel {
                Note("Wynik dzisiaj")
                val today = d.getDouble("today_usd")
                Text(money(today), fontSize = 36.sp, fontWeight = FontWeight.Bold, color = tint(today))
                Note("transakcje: ${d.getInt("today_n")}, na plus: ${d.getInt("today_wins")}")
            }
        }
        item { Panel(openTrades) { Pair2("Portfel demo", "%.2f $ ›".format(PL, d.getDouble("equity_usd"))) } }
        if (positions.isNotEmpty()) item { Note("Otwarte pozycje (${positions.size})") }
        items(positions) { p ->
            Panel({ openPosition(p.getString("id")) }) {
                val pnl = if (p.isNull("pnl_pct")) null else p.getDouble("pnl_pct")
                Pair2(p.getString("name"), pnl?.let { "%+.1f%%".format(PL, it) } ?: "brak ceny", pnl?.let(::tint) ?: Muted, true)
                if (!p.isNull("age_min")) Note("otwarta ${ago((p.getDouble("age_min") * 60).toLong())} temu")
            }
        }
    }
    // przed wczytaniem danych przycisk skakałby w dół pod palcem
    if (d != null || snap.error != null) item {
        OutlinedButton(
            onClick = { activity.toggle(snap.running) },
            modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
            border = BorderStroke(1.dp, if (snap.running) Minus else Accent),
        ) { Text(if (snap.running) "Zatrzymaj bota" else "Uruchom bota", color = if (snap.running) Minus else Accent) }
    }
}

@Composable
private fun TradesScreen(d: JSONObject?, open: (String) -> Unit) {
    var range by rememberSaveable { mutableStateOf(0) }
    val from = Calendar.getInstance().apply {
        set(Calendar.HOUR_OF_DAY, 0); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0)
        add(Calendar.DAY_OF_MONTH, -listOf(0, 6, 29)[range])
    }.timeInMillis / 1000
    val trades = d?.getJSONArray("trades").objects().filter { it.getDouble("ts") >= from }
    Screen {
        item { Chips(listOf("Dziś", "7 dni", "30 dni"), range) { range = it } }
        item {
            Panel {
                val sum = trades.sumOf { it.getDouble("pnl_usd") }
                Pair2("transakcje: ${trades.size}, na plus: ${trades.count { it.getDouble("pnl_usd") > 0 }}", money(sum), tint(sum), true)
            }
        }
        if (trades.isEmpty()) item { Note("Brak zamkniętych transakcji w tym okresie.") }
        items(trades) { t ->
            Panel({ open(t.getString("trade_id")) }) {
                val usd = t.getDouble("pnl_usd")
                Pair2(t.getString("name"), money(usd), tint(usd), true)
                Row {
                    Box(Modifier.weight(1f)) {
                        val time = SimpleDateFormat("d.MM HH:mm", PL).format(Date((t.getDouble("ts") * 1000).toLong()))
                        Note("$time, ${t.getString("reason")}")
                    }
                    Note("%+.0f%%".format(PL, t.getDouble("pnl_pct")))
                }
            }
        }
    }
}

@Composable
private fun LogScreen(activity: MainActivity, lines: List<String>) {
    var filter by rememberSaveable { mutableStateOf(0) }
    var query by rememberSaveable { mutableStateOf("") }
    val shown = lines.filter {
        when (filter) {
            1 -> " ERROR " in it || " WARNING " in it || "błęd" in it
            2 -> "WEJŚCIE" in it || "WYJŚCIE" in it
            else -> true
        } && it.contains(query, ignoreCase = true)
    }
    Column(Modifier.fillMaxSize().padding(16.dp, 4.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Chips(listOf("Wszystko", "Błędy", "Transakcje"), filter) { filter = it }
        OutlinedTextField(query, { query = it }, label = { Text("Szukaj w logu") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), reverseLayout = true) {
            items(shown.asReversed()) { Text(it, fontFamily = FontFamily.Monospace, fontSize = 11.sp) }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                activity.getSystemService(ClipboardManager::class.java)
                    .setPrimaryClip(ClipData.newPlainText("log", shown.joinToString("\n")))
            }, modifier = Modifier.weight(1f)) { Text("Kopiuj") }
            OutlinedButton(onClick = {
                val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, shown.joinToString("\n"))
                activity.startActivity(Intent.createChooser(send, "Udostępnij log"))
            }, modifier = Modifier.weight(1f)) { Text("Udostępnij") }
        }
    }
}

@Composable
private fun SettingsScreen(activity: MainActivity, d: JSONObject?, open: (String) -> Unit) = Screen {
    item { Note("Bot") }
    item { Panel({ open("config") }) { Pair2("Konfiguracja bota", d?.let { "Papier, %.0f $ ›".format(PL, it.getDouble("trade_usd")) } ?: "›") } }
    item { Panel({ open("keys") }) { Pair2("Klucze API", "›") } }
    item { Panel({ open("ai") }) { Pair2("Doradca AI", "›") } }
    item { Panel({ open("setup") }) { Pair2("Kreator od początku", "4 kroki ›") } }
    item { Panel({ open("tour") }) { Pair2("Samouczek", "5 kroków ›") } }
    item { Note("Dane i model") }
    item { Panel({ open("export") }) { Pair2("Eksport danych", "›") } }
    item { Panel({ open("import") }) { Pair2("Import danych", "›") } }
    item { Panel({ open("model") }) { Pair2("Model ML", "›") } }
    item { Note("Telefon") }
    item {
        val allowed = activity.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(activity.packageName)
        Panel(if (allowed) null else ({ activity.askBatteryExemption() })) {
            Pair2("Praca w tle", if (allowed) "dozwolona" else "zezwól ›")
        }
    }
}

internal val PL = Locale("pl", "PL")
internal fun money(v: Double) = (if (v < 0) "−" else "+") + "%.2f $".format(PL, abs(v))
internal fun tint(v: Double) = if (v < 0) Minus else Plus
internal fun ago(seconds: Long) = when {
    seconds < 90 -> "$seconds s"
    seconds < 5400 -> "${seconds / 60} min"
    else -> "${seconds / 3600} godz."
}

internal fun JSONArray?.objects(): List<JSONObject> = if (this == null) emptyList() else (0 until length()).map { getJSONObject(it) }

private fun logTail(file: File, bytes: Long = 65536): List<String> {
    if (!file.exists()) return emptyList()
    RandomAccessFile(file, "r").use { f ->
        f.seek(maxOf(0, f.length() - bytes))
        val buffer = ByteArray((f.length() - f.filePointer).toInt())
        f.readFully(buffer)
        return buffer.decodeToString().lines().filter { it.isNotBlank() }
    }
}
