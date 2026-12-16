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
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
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
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import com.chaquo.python.Python
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

internal val Bg: Color @Composable get() = if (LocalLight.current) Color(0xFFF5F7FB) else Color(0xFF0B0E14)
internal val CardBg: Color @Composable get() = if (LocalLight.current) Color(0xFFFFFFFF) else Color(0xFF141923)
internal val Raised: Color @Composable get() = if (LocalLight.current) Color(0xFFE7EBF4) else Color(0xFF1C2230)
internal val Line: Color @Composable get() = if (LocalLight.current) Color(0xFFCFD6E4) else Color(0xFF232B3B)
internal val Ink: Color @Composable get() = if (LocalLight.current) Color(0xFF151B2B) else Color(0xFFF3F5FA)
internal val Muted: Color @Composable get() = if (LocalLight.current) Color(0xFF4C596F) else Color(0xFF9AA5B7)
internal val Accent: Color @Composable get() = if (LocalLight.current) Color(0xFF5A3CC6) else Color(0xFF9D8FFF)
internal val AccentBg: Color @Composable get() = if (LocalLight.current) Color(0xFFE7DFFF) else Color(0xFF292442)
internal val Plus: Color @Composable get() = if (LocalLight.current) Color(0xFF006B4C) else Color(0xFF2ED6A1)
internal val Minus: Color @Composable get() = if (LocalLight.current) Color(0xFFB71B3F) else Color(0xFFFF647C)
internal val Warning: Color @Composable get() = if (LocalLight.current) Color(0xFF8B5100) else Color(0xFFFFB547)
private val Paper: Color @Composable get() = if (LocalLight.current) Color(0xFF185CAD) else Color(0xFF69B8FF)

private enum class Tab(val label: String, val icon: String) {
    START("Start", "M4 11l8-7 8 7v9h-5v-6H9v6H4z"),
    SCANNER("Skaner", "M3 12a9 9 0 1 0 9-9M7 12a5 5 0 1 0 5-5M12 12L21 3"),
    ACTIVITY("Aktywność", "M4 20V10M10 20V4M16 20v-8M22 20H2"),
    WALLET("Portfel", "M3 6h18v13H3zM3 10h18M16 15h2"),
    SETTINGS("Ustawienia", "M4 7h10M18 7h2M4 17h4M12 17h8M14 7a2 2 0 1 0 4 0a2 2 0 1 0-4 0M8 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0"),
}

private enum class ActivitySection(val label: String) { POSITIONS("Pozycje"), HISTORY("Historia"), EVENTS("Zdarzenia") }
private enum class WalletSection(val label: String) { OVERVIEW("Saldo"), STRATEGIES("Strategie"), REPLAY("Replay"), WATCHED("Adresy") }

internal class Snapshot(val running: Boolean, val data: JSONObject?, val error: String?, val log: List<String>)

@Composable
fun App(activity: MainActivity) {
    var tab by rememberSaveable { mutableStateOf(Tab.START) }
    var detail by rememberSaveable { mutableStateOf<String?>(null) }
    var activitySection by rememberSaveable { mutableStateOf(ActivitySection.POSITIONS) }
    var walletSection by rememberSaveable { mutableStateOf(WalletSection.OVERVIEW) }
    BackHandler(detail != null) { detail = null }
    var snap by remember { mutableStateOf(Snapshot(false, null, null, emptyList())) }
    // kreator sam się otwiera, dopóki bot nie jest skonfigurowany
    var offeredSetup by rememberSaveable { mutableStateOf(false) }
    if (!offeredSetup && snap.data?.optBoolean("configured", true) == false) {
        offeredSetup = true
        detail = "setup"
    }
    val scope = rememberCoroutineScope()
    var shadow by remember { mutableStateOf(JSONObject()) }
    var syncing by remember { mutableStateOf(false) }
    var generation by remember { mutableIntStateOf(0) }
    fun change(payload: JSONObject) {
        if (syncing) return
        syncing = true
        generation++
        scope.launch {
            val reply = python(activity,"shadow_update",payload.toString())
            if (reply.optBoolean("ok")) {
                shadow = reply
                if (detail == "risk") detail = null
            }
            val msg = if (reply.optBoolean("ok")) "Zapisano" else reply.optString("message","Błąd zapisu")
            android.widget.Toast.makeText(activity,msg,android.widget.Toast.LENGTH_LONG).show()
            syncing = false
        }
    }
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                val request = generation
                if (!syncing) {
                    val response = python(activity,"shadow_state")
                    if (generation == request) shadow = response
                }
                delay(10000)
            }
        }
    }
    // odświeżamy tylko, gdy ekran jest widoczny
    LaunchedEffect(owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                val running = BotService.running
                snap = withContext(Dispatchers.IO) {
                    var log = emptyList<String>()
                    try {
                        BotService.startPython(activity)
                        val api = Python.getInstance().getModule("android_api")
                        val directory = activity.filesDir.absolutePath
                        log = api.callAttr("log_tail", directory).toString().lines().filter { it.isNotBlank() }
                        val json = api.callAttr("state", directory).toString()
                        Snapshot(running, JSONObject(json), null, log)
                    } catch (e: Exception) {
                        Snapshot(running, snap.data, "Błąd odczytu danych bota", log)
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
    LaunchedEffect(touring, tour) {
        if (touring) {
            val step = TOUR[tour]
            tab = step.tab
            step.section?.let { activitySection = it }
        }
    }
    fun endTour() {
        MainActivity.prefs(activity).edit().putBoolean("tour_done", true).apply()
        tour = -1
        tab = Tab.START
    }
    BackHandler(touring) { endTour() }
    fun showHistory() {
        activitySection = ActivitySection.HISTORY
        tab = Tab.ACTIVITY
    }
    val prefs = MainActivity.prefs(activity)
    var theme by remember { mutableStateOf(prefs.getInt("theme",0)) }
    val light = theme == 1 || (theme == 2 && !androidx.compose.foundation.isSystemInDarkTheme())
    CryptoBotTheme(light) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.safeDrawingPadding(), horizontalAlignment = Alignment.CenterHorizontally) {
                Box(Modifier.weight(1f).widthIn(max = 680.dp).fillMaxWidth()) {
                    Column(Modifier.fillMaxSize()) {
                        val route = detail
                        if (route == null) Header(tab, shadow.optJSONObject("config")?.label("mode") ?: "—") { detail = "mode" }
                        snap.error?.let {
                            Box(Modifier.padding(horizontal = 16.compactDp, vertical = 6.dp)) {
                                Panel { Note("Nie można odczytać danych: $it", Minus) }
                            }
                        }
                        if (route != null) {
                            val id = route.substringAfter(':')
                            when (route.substringBefore(':')) {
                                "mode" -> Readiness(shadow,snap.running,::change) { detail = null }
                                "risk" -> Screen {
                                    item { BackHeader("Ryzyko i wykonanie") { detail = null } }
                                    item { Panel {
                                        Note("Tylko SHADOW · 100 pb = 1% · nowe ustawienia dotyczą kolejnych wejść")
                                        val config = shadow.optJSONObject("config")
                                        if (config == null) Note(shadow.problem()) else {
                                            AmountForm(JSONObject(config.toString()).put("revision",shadow.getLong("revision")), false, syncing, ::change)
                                        }
                                    } }
                                }
                                "log" -> Column { BackHeader("Log") { detail = null }; LogScreen(activity, snap.log) }
                                "tutorial" -> Screen {
                                    item { BackHeader("Samouczek") { detail = null } }
                                    item { Button(onClick = { detail = null; tour = 0 }) { Text("Rozpocznij przewodnik") } }
                                    items(TOUR.size) { i -> Panel({ detail = null; tour = i }) {
                                        SectionTitle(TOUR[i].title)
                                        Note(TOUR[i].message)
                                    } }
                                }
                                "app" -> AppOptions(activity, snap, theme, {
                                    theme = it
                                    prefs.edit().putInt("theme",it).apply()
                                }) { detail = null }
                                "pos" -> PositionScreen(activity, snap.data, id) { detail = null }
                                "trade" -> TradeScreen(activity, id) { detail = null }
                                "setup" -> SetupWizard(activity,shadow,::change) { detail = null }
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
                            Tab.SCANNER -> Scanner(activity,snap.data?.optInt("scan_sec") ?: 150)
                            Tab.START -> StartScreen(
                                activity, snap, shadow, ::change, { activitySection = ActivitySection.EVENTS; tab = Tab.ACTIVITY },
                                openWallet = { walletSection = WalletSection.OVERVIEW; tab = Tab.WALLET },
                                openPosition = { detail = "pos:$it" },
                            )
                            Tab.ACTIVITY -> {
                                Segments(ActivitySection.entries.map { it.label }, activitySection.ordinal) {
                                    activitySection = ActivitySection.entries[it]
                                }
                                when (activitySection) {
                                    ActivitySection.POSITIONS -> PositionsScreen(snap) { detail = "pos:$it" }
                                    ActivitySection.HISTORY -> TradesScreen(snap.data) { detail = "trade:$it" }
                                    ActivitySection.EVENTS -> Events(activity,snap.data,shadow)
                                }
                            }
                            Tab.WALLET -> {
                                Segments(WalletSection.entries.map { it.label }, walletSection.ordinal) {
                                    walletSection = WalletSection.entries[it]
                                }
                                when (walletSection) {
                                    WalletSection.OVERVIEW -> PortfolioScreen(activity, ::showHistory) { detail = it }
                                    WalletSection.STRATEGIES -> Strategies(shadow)
                                    WalletSection.REPLAY -> Replay(activity,shadow)
                                    WalletSection.WATCHED -> WatchListScreen(
                                        activity, snap.data, { walletSection = WalletSection.OVERVIEW },
                                    ) { detail = "watch:$it" }
                                }
                            }
                            Tab.SETTINGS -> SettingsScreen(
                                activity, snap.data,
                                openLog = { detail = "log" },
                            ) { detail = it }
                        }
                    }
                    if (touring) TourCard(tour, ::endTour, { tour-- }) { if (tour < TOUR.lastIndex) tour++ else endTour() }
                }
                if (detail != "setup") NavBar(tab, enabled = !touring) { tab = it; detail = null }
            }
        }
    }
}

private data class TourStep(
    val tab: Tab,
    val title: String,
    val message: String,
    val section: ActivitySection? = null,
)

private val TOUR = listOf(
    TourStep(Tab.START, "Twój portfel", "Sprawdź kapitał PAPER, wynik dnia i historię wartości."),
    TourStep(Tab.START, "Tryb handlu", "Dotknij trybu u góry ekranu po zakończeniu samouczka. SHADOW testuje koszty, LIVE jest zablokowany."),
    TourStep(Tab.SCANNER, "Skaner", "Sprawdź decyzje, powody odrzuceń i dodaj token do obserwowanych."),
    TourStep(Tab.ACTIVITY, "Pozycje", "Pasek przedstawia odległość od SL i TP. Dotknij pozycji, aby otworzyć jej wykres.", ActivitySection.POSITIONS),
    TourStep(Tab.START, "Kontrola", "Pauza blokuje wejścia. Zatrzymanie bota przerywa także monitorowanie pozycji."),

)

@Composable
private fun BoxScope.TourCard(step: Int, skip: () -> Unit, previous: () -> Unit, next: () -> Unit) {
    // przyciemnienie łapie dotknięcia, żeby nie klikać w ekran pod spodem
    Box(Modifier.matchParentSize().background(Color(0xB3000000)).clickable(remember { MutableInteractionSource() }, null) {})
    Column(Modifier.align(Alignment.BottomCenter).padding(16.dp)) {
        Panel {
            Note("Krok ${step + 1} z ${TOUR.size}")
            Text(TOUR[step].title, fontSize = 20.compactSp, fontWeight = FontWeight.Bold)
            Text(TOUR[step].message, modifier = Modifier.padding(vertical = 8.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                if (step > 0) TextButton(onClick = previous) { Text("Wstecz") }
                TextButton(onClick = skip) { Text("Pomiń") }
                Button(onClick = next) { Text(if (step == TOUR.lastIndex) "Gotowe" else "Dalej") }
            }
        }
    }
}

@Composable
private fun Header(tab: Tab, mode: String, open: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.compactDp, vertical = 12.compactDp),
        horizontalArrangement = Arrangement.spacedBy(8.compactDp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (tab == Tab.START) {
            Box(
                Modifier.size(28.dp).background(Accent, RoundedCornerShape(8.dp)),
                contentAlignment = Alignment.Center,
            ) { AppIcon("M7 16v-5M12 18V6M17 15V9", Bg) }
        }
        Text(
            if (tab == Tab.START) "CryptoBot" else tab.label,
            fontSize = 21.compactSp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f),
        )
        Text(
            mode.uppercase(), color = if (mode == "shadow") Accent else Paper, fontSize = 12.compactSp, fontWeight = FontWeight.Bold,
            modifier = Modifier.clickable(onClick = open).border(1.dp, Paper, RoundedCornerShape(50)).padding(horizontal = 10.dp, vertical = 5.dp),
        )
    }
}

@Composable
private fun AppIcon(icon: String, color: Color) {
    val path = remember(icon) { PathParser().parsePathString(icon).toPath() }
    Canvas(Modifier.size(22.dp)) {
        scale(size.width / 24f, pivot = androidx.compose.ui.geometry.Offset.Zero) {
            drawPath(path, color, style = Stroke(1.8f, cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
    }
}

@Composable
private fun NavBar(current: Tab, enabled: Boolean, select: (Tab) -> Unit) {
    HorizontalDivider(color = Line)
    Box(Modifier.fillMaxWidth().background(CardBg), contentAlignment = Alignment.Center) {
        BoxWithConstraints(Modifier.widthIn(max = 680.dp).fillMaxWidth()) {
            val paddingPx = with(LocalDensity.current) { 2.dp.roundToPx() }
            val labelWidthPx = constraints.maxWidth / Tab.entries.size - 2 * paddingPx
            val labelSize = fittedLabelSize(
                Tab.entries.map { it.label }, labelWidthPx, 12.compactSp, FontWeight.SemiBold,
            )
            Row(Modifier.fillMaxWidth().selectableGroup()) {
                Tab.entries.forEach { tab ->
                    val selected = tab == current
                    Column(
                        Modifier.weight(1f).heightIn(min = 60.compactDp.coerceAtLeast(48.dp))
                            .selectable(selected, enabled = enabled, role = Role.Tab, onClick = { select(tab) })
                            .padding(vertical = 7.compactDp, horizontal = 2.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Box(
                            Modifier.background(if (selected) AccentBg else Color.Transparent, RoundedCornerShape(12.dp))
                                .padding(horizontal = 14.dp, vertical = 3.dp)
                        ) { AppIcon(tab.icon, if (selected) Accent else Muted) }
                        Text(
                            tab.label, color = if (selected) Ink else Muted, fontSize = labelSize,
                            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                            textAlign = TextAlign.Center, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }
}

@Composable
internal fun Segments(labels: List<String>, current: Int, select: (Int) -> Unit) {
    val shape = RoundedCornerShape(13.dp)
    BoxWithConstraints(
        Modifier.fillMaxWidth().padding(horizontal = 16.compactDp).padding(bottom = 8.compactDp)
            .background(CardBg, shape).border(1.dp, Line, shape).padding(4.dp),
    ) {
        val spacingPx = with(LocalDensity.current) { 4.dp.roundToPx() }
        val labelWidthPx = (constraints.maxWidth - (labels.size - 1) * spacingPx) / labels.size - 2 * spacingPx
        val labelSize = fittedLabelSize(labels, labelWidthPx, LocalTextStyle.current.fontSize)
        Row(Modifier.fillMaxWidth().selectableGroup(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            labels.forEachIndexed { index, label ->
                val selected = index == current
                Box(
                    Modifier.weight(1f).heightIn(min = 48.dp).clip(RoundedCornerShape(9.dp))
                        .background(if (selected) Raised else Color.Transparent)
                        .selectable(selected, role = Role.Tab, onClick = { select(index) })
                        .padding(horizontal = 4.dp, vertical = 6.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        label, color = if (selected) Ink else Muted, fontSize = labelSize,
                        textAlign = TextAlign.Center, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

@Composable
private fun fittedLabelSize(
    labels: List<String>, widthPx: Int, preferred: TextUnit, fontWeight: FontWeight? = null,
): TextUnit {
    val density = LocalDensity.current
    val measurer = rememberTextMeasurer()
    val style = LocalTextStyle.current.let { it.copy(fontWeight = fontWeight ?: it.fontWeight) }
    return remember(labels, widthPx, preferred, style, density, measurer) {
        fun fits(size: Float) = labels.all { label ->
            measurer.measure(
                AnnotatedString(label), style.copy(fontSize = size.sp), softWrap = false, maxLines = 1,
            ).size.width <= widthPx
        }

        if (fits(preferred.value)) {
            preferred
        } else {
            // Zachowaj co najmniej rozmiar etykiety przy systemowej skali 100%.
            var lower = minOf(preferred.value, with(density) { preferred.value.dp.toSp().value })
            var upper = preferred.value
            repeat(6) {
                val middle = (lower + upper) / 2
                if (fits(middle)) lower = middle else upper = middle
            }
            lower.sp
        }
    }
}

@Composable
internal fun Panel(onClick: (() -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) {
    val shape = RoundedCornerShape(16.compactDp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(CardBg).border(1.dp, Line, shape)
            .then(if (onClick != null) Modifier.heightIn(min = 48.dp).clickable(onClick = onClick) else Modifier)
            .padding(16.compactDp, 12.compactDp),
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
internal fun Note(text: String, color: Color = Muted, modifier: Modifier = Modifier) =
    Text(text, color = color, modifier = modifier, fontSize = 13.compactSp)

@Composable
internal fun Screen(content: androidx.compose.foundation.lazy.LazyListScope.() -> Unit) {
    LazyColumn(
        Modifier.fillMaxSize(), contentPadding = PaddingValues(16.compactDp, 4.dp, 16.compactDp, 12.compactDp),
        verticalArrangement = Arrangement.spacedBy(10.compactDp), content = content,
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun Chips(options: List<String>, selected: Int, select: (Int) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
        options.forEachIndexed { i, label ->
            FilterChip(selected = i == selected, onClick = { select(i) }, label = { Text(label) })
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StartScreen(
    activity: MainActivity, snap: Snapshot, shadow: JSONObject, change: (JSONObject) -> Unit, events: () -> Unit, openWallet: () -> Unit, openPosition: (String) -> Unit,
) = Screen {
    val data = snap.data
    val positions = data?.getJSONArray("positions").objects()
    item {
        Panel {
            val statusColor = if (snap.running) Plus else Warning
            FlowRow(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Row(
                    Modifier.align(Alignment.CenterVertically).padding(end = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.compactDp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.size(8.dp).background(statusColor, RoundedCornerShape(50)))
                    Text(if (snap.running) "Bot działa" else "Bot zatrzymany", fontWeight = FontWeight.SemiBold)
                }
                data?.num("state_age")?.let {
                    Note("Obieg ${ago(it.toLong())} temu", modifier = Modifier.align(Alignment.CenterVertically))
                }
            }
            if (!snap.running && positions.isNotEmpty()) {
                Spacer(Modifier.height(6.dp))
                Note("Otwarte pozycje: ${positions.size}. Bot nie monitoruje ich po zatrzymaniu.", Warning)
            }
        }
    }
    if (data != null || snap.error != null) item {
        if (snap.running) {
            OutlinedButton(
                onClick = { activity.toggle(true) },
                modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
                border = BorderStroke(1.dp, Minus),
                colors = ButtonDefaults.outlinedButtonColors(contentColor = Minus),
            ) { Text("Zatrzymaj bota") }
        } else {
            Button(
                onClick = { activity.toggle(false) },
                modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
            ) { Text("Uruchom bota") }
        }
    }
    if (data == null) {
        if (snap.error == null) item { Panel { Note("Wczytywanie danych bota…") } }
    } else {
        item { Dashboard(activity, data, events, openWallet) }
        item { ModePanel(shadow,snap.running,change) }
        item { SectionTitle("Otwarte pozycje") }
        if (positions.isEmpty()) item { Panel { Note("Brak otwartych pozycji.") } }
        items(positions) { position -> PositionCard(position) { openPosition(position.getString("id")) } }
    }
}

@Composable
private fun PositionsScreen(snap: Snapshot, open: (String) -> Unit) {
    Screen {
        val positions = snap.data?.getJSONArray("positions").objects()
        if (snap.data != null) {
            item {
                Panel {
                    Pair2("Otwarte pozycje", positions.size.toString(), Ink, bold = true)
                    val exposure = positions.sumOf { it.optDouble("usd",0.0) }
                    Pair2("Ekspozycja PAPER","%.2f USD".format(PL,exposure))
                    if (positions.all { !it.isNull("pnl_pct") }) {
                        val net = positions.sumOf { it.optDouble("usd") * it.optDouble("pnl_pct") / 100 }
                        Pair2("Niezrealizowany wynik",money(net),tint(net))
                    }
                    if (positions.isEmpty()) {
                        Note("Brak otwartych pozycji.")
                    } else if (!snap.running) {
                        Note("Bot jest zatrzymany i nie monitoruje otwartych pozycji.", Warning)
                    }
                }
            }
            items(positions) { position ->
                PositionCard(position, showLevels = true) { open(position.getString("id")) }
            }
        } else if (snap.error == null) {
            item { Panel { Note("Wczytywanie pozycji…") } }
        }
    }
}

@Composable
private fun PositionCard(position: JSONObject, showLevels: Boolean = false, open: () -> Unit) {
    Panel(open) {
        val pnl = position.num("pnl_pct")
        Pair2(
            position.getString("name"), pnl?.let { "%+.1f%%".format(PL, it) } ?: "Brak ceny",
            pnl?.let { tint(it) } ?: Muted, bold = true,
        )
        val age = position.num("age_min")?.let { "otwarta ${ago((it * 60).toLong())} temu" }
        Note(listOfNotNull(position.optString("arm").takeIf { it.isNotBlank() }, age).joinToString(" · "))
        if (showLevels) PositionLevels(position)
    }
}

@Composable
internal fun SectionTitle(text: String) {
    Text(text, modifier = Modifier.padding(vertical = 3.dp), color = Ink, fontWeight = FontWeight.SemiBold)
}

@Composable
private fun TradesScreen(d: JSONObject?, open: (String) -> Unit) {
    var range by rememberSaveable { mutableStateOf(0) }
    val from = Calendar.getInstance().apply {
        set(Calendar.HOUR_OF_DAY, 0); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0)
        add(Calendar.DAY_OF_MONTH, -listOf(0, 6, 29)[range])
    }.timeInMillis / 1000
    var result by rememberSaveable { mutableStateOf(0) }
    var arm by rememberSaveable { mutableStateOf("Wszystkie") }
    val all = d?.getJSONArray("trades").objects()
    val arms = listOf("Wszystkie") + all.map { it.label("arm") }.distinct().sorted()
    val trades = all.filter { it.getDouble("ts") >= from && (arm == arms.first() || arm == it.label("arm")) &&
        (result == 0 || if (result == 1) it.getDouble("pnl_usd") > 0 else it.getDouble("pnl_usd") < 0) }
    Screen {
        if (d == null) {
            item { Panel { Note("Wczytywanie historii…") } }
            return@Screen
        }
        item { Chips(listOf("Wynik","Zyski","Straty"),result) { result = it } }
        item { Chips(arms,arms.indexOf(arm)) { arm = arms[it] } }
        item { Chips(listOf("Dziś", "7 dni", "30 dni"), range) { range = it } }
        item {
            Panel {
                if (trades.isNotEmpty()) Pair2("Skuteczność","%.1f%%".format(PL,100.0*trades.count { it.optDouble("pnl_usd") > 0 } / trades.size))
                val sum = trades.sumOf { it.getDouble("pnl_usd") }
                Pair2("transakcje: ${trades.size}, na plus: ${trades.count { it.getDouble("pnl_usd") > 0 }}", money(sum), tint(sum), true)
            }
        }
        if (trades.isEmpty()) item { Panel { Note("Brak zamkniętych transakcji w tym okresie.") } }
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
            3 -> " INFO " in it
            4 -> " WARNING " in it
            5 -> " DEBUG " in it
            2 -> "WEJŚCIE" in it || "WYJŚCIE" in it
            else -> true
        } && it.contains(query, ignoreCase = true)
    }
    Column(Modifier.fillMaxSize().padding(16.compactDp, 4.dp), verticalArrangement = Arrangement.spacedBy(8.compactDp)) {
        Chips(listOf("Wszystko", "Problemy", "Transakcje", "Info", "Warn", "Debug"), filter) { filter = it }
        OutlinedTextField(query, { query = it }, label = { Text("Szukaj w logu") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        LazyColumn(Modifier.weight(1f).fillMaxWidth(), reverseLayout = true) {
            items(shown.asReversed()) { Text(it, fontFamily = FontFamily.Monospace, fontSize = 11.sp) }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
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
private fun SettingsScreen(activity: MainActivity, data: JSONObject?, openLog: () -> Unit, open: (String) -> Unit) = Screen {
    item { SectionTitle("Handel") }
    item { SettingsRow("Tryb i gotowość LIVE") { open("mode") } }
    item { SettingsRow("Ryzyko i wykonanie", "Limity, opłaty i poślizg SHADOW") { open("risk") } }
    item { SettingsRow("Aplikacja", "Powiadomienia, diagnostyka i wersja") { open("app") } }
    item { SectionTitle("Bot i połączenia") }
    item {
        SettingsRow("Konfiguracja bota", data?.let { "Papier · %.0f $ na transakcję".format(PL, it.getDouble("trade_usd")) }) {
            open("config")
        }
    }
    item { SettingsRow("Klucze API", "Dostęp do usług i dostawców danych") { open("keys") } }
    item {
        val allowed = activity.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(activity.packageName)
        if (allowed) {
            Panel { Pair2("Praca w tle", "Dozwolona", Plus) }
        } else {
            SettingsRow("Praca w tle", "Zarządzaj oszczędzaniem baterii") { activity.askBatteryExemption() }
        }
    }
    item { SectionTitle("Dane i diagnostyka") }
    item { SettingsRow("Log", "Wyszukiwanie i udostępnianie wpisów", openLog) }
    item { SettingsRow("Eksport danych") { open("export") } }
    item { SettingsRow("Import danych", "Podgląd pliku przed zatwierdzeniem") { open("import") } }
    item { SectionTitle("AI i uczenie maszynowe") }
    item { SettingsRow("Doradca AI") { open("ai") } }
    item { SettingsRow("Model ML") { open("model") } }
    item { SectionTitle("Pomoc") }
    item { SettingsRow("Kreator od początku", "4 kroki") { open("setup") } }
    item { SettingsRow("Samouczek", "5 kroków") { open("tutorial") } }
}

@Composable
private fun SettingsRow(title: String, subtitle: String? = null, open: () -> Unit) {
    Panel(open) {
        Pair2(title, "›", Accent, bold = true)
        subtitle?.let { Note(it) }
    }
}

internal val PL = Locale("pl", "PL")
internal fun money(v: Double) = (if (v < 0) "−" else "+") + "%.2f $".format(PL, abs(v))
@Composable
internal fun tint(v: Double) = if (v < 0) Minus else Plus
internal fun ago(seconds: Long) = when {
    seconds < 90 -> "$seconds s"
    seconds < 5400 -> "${seconds / 60} min"
    else -> "${seconds / 3600} godz."
}

internal fun JSONArray?.objects(): List<JSONObject> = if (this == null) emptyList() else (0 until length()).map { getJSONObject(it) }
