package pl.cryptobot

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
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

internal val Bg: Color @Composable get() = if (LocalLight.current) Color(0xFFF5F7FB) else Color(0xFF0B0E14)
internal val CardBg: Color @Composable get() = if (LocalLight.current) Color(0xFFFFFFFF) else Color(0xFF141923)
internal val Raised: Color @Composable get() = if (LocalLight.current) Color(0xFFE7EBF4) else Color(0xFF1C2230)
internal val Line: Color @Composable get() = if (LocalLight.current) Color(0xFFCFD6E4) else Color(0xFF232B3B)
internal val Ink: Color @Composable get() = if (LocalLight.current) Color(0xFF151B2B) else Color(0xFFF3F5FA)
internal val Muted: Color @Composable get() = if (LocalLight.current) Color(0xFF4C596F) else Color(0xFF8B95A7)
internal val Accent: Color @Composable get() = if (LocalLight.current) Color(0xFF5A3CC6) else Color(0xFF8B7CFF)
internal val AccentBg: Color @Composable get() = if (LocalLight.current) Color(0xFFE7DFFF) else Color(0xFF292442)
internal val Plus: Color @Composable get() = if (LocalDisplay.current.accessible) Paper else if (LocalLight.current) Color(0xFF006B4C) else Color(0xFF2ED6A1)
internal val Minus: Color @Composable get() = if (LocalDisplay.current.accessible) Warning else if (LocalLight.current) Color(0xFFB71B3F) else Color(0xFFFF647C)
internal val Warning: Color @Composable get() = if (LocalLight.current) Color(0xFF8B5100) else Color(0xFFFFB547)
private val Paper: Color @Composable get() = if (LocalLight.current) Color(0xFF185CAD) else Color(0xFF69B8FF)

internal enum class Tab(val label: String, val icon: String) {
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
    var parent by rememberSaveable { mutableStateOf<String?>(null) }
    fun leave() { detail=parent; parent=null }
    fun child(target:String) { parent=detail; detail=target }
    BackHandler(detail != null) { leave() }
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
                val log=try {
                    activity.readApi("log_tail").lines().filter { it.isNotBlank() }
                } catch(cancelled:kotlinx.coroutines.CancellationException) {
                    throw cancelled
                } catch(_:Exception) { emptyList() }
                val data=python(activity,"state")
                snap = if(data.has("positions") && data.has("trades")) Snapshot(running,data,null,log)
                    else Snapshot(running,snap.data,"Błąd odczytu danych bota",log)
                delay(3000)
            }
        }
    }
    // samouczek: raz po skonfigurowaniu, potem tylko na życzenie z Ustawień
    var tour by rememberSaveable {
        mutableStateOf(if (MainActivity.prefs(activity).getBoolean("tour_done", false)) -1 else 0)
    }
    var visited by remember { mutableIntStateOf(MainActivity.prefs(activity).getInt("visited",0)) }
    val touring = tour >= 0 && detail == null && snap.data?.optBoolean("configured") == true
    LaunchedEffect(touring, tour) {
        if (touring) {
            visited=visited or (1 shl tour)
            MainActivity.prefs(activity).edit().putInt("visited",visited).apply()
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
    CryptoBotTheme(light,displaySettings(activity)) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.safeDrawingPadding(), horizontalAlignment = Alignment.CenterHorizontally) {
                Box(Modifier.weight(1f).widthIn(max = 680.dp).fillMaxWidth()) {
                    Column(Modifier.fillMaxSize()) {
                        val route = detail
                        if (route == null) Header(snap.running, shadow.optJSONObject("config")?.label("mode") ?: "—") { detail = "mode" }
                        snap.error?.let {
                            Box(Modifier.padding(horizontal = 16.compactDp, vertical = 6.dp)) {
                                Panel { Note("Nie można odczytać danych: $it", Minus) }
                            }
                        }
                        if (route != null) {
                            val id = route.substringAfter(':')
                            when (route.substringBefore(':')) {
                                "appearance" -> Appearance(activity,theme,{ theme=it; prefs.edit().putInt("theme",it).apply() },::leave)
                                "language" -> Language(activity,::leave)
                                "about" -> About(activity,snap,::leave)
                                "notifications" -> Inbox(activity,::leave)
                                "connections" -> Connections(activity,::leave)
                                "trading" -> TradingRules(activity,::leave)
                                "copyStats" -> CopyStats(activity,::leave)
                                "lessons" -> Lessons(snap.data,::leave)
                                "runtime" -> RuntimeScreen(activity,snap,::leave)
                                "mode" -> Readiness(shadow,snap.running,::change) { detail = null }
                                "risk" -> Screen {
                                    item { BackHeader(bi("Ryzyko i wykonanie","Risk & execution")) { detail = null } }
                                    item { Panel {
                                        Note(bi("Tylko SHADOW · 100 pb = 1% · nowe ustawienia dotyczą kolejnych wejść","SHADOW only · 100 bp = 1% · changes apply to new entries"))
                                        val config = shadow.optJSONObject("config")
                                        if (config == null) Note(shadow.problem()) else {
                                            AmountForm(JSONObject(config.toString()).put("revision",shadow.getLong("revision")), false, syncing, ::change)
                                        }
                                    } }
                                }
                                "log" -> LogScreen(activity,snap,::leave)
                                "tutorial" -> Screen {
                                    item { BackHeader(bi("Samouczek","Tutorial"),::leave) }
                                    item { Panel {
                                        Pair2(bi("Twój postęp","Your progress"),visited.countOneBits().toString()+" / "+TOUR.size)
                                        LinearProgressIndicator(progress={ visited.countOneBits()/TOUR.size.toFloat() },modifier=Modifier.fillMaxWidth().padding(vertical=10.dp))
                                    } }
                                    item { Button(onClick = { parent=null; detail = null; tour = 0 }) { Text(bi("Rozpocznij przewodnik","Start tour")) } }
                                    items(TOUR.size) { i -> Panel({ parent=null; detail = null; tour = i }) {
                                        Pair2(tourText(i).first,if((visited and (1 shl i))!=0) "✓" else "›",Plus,true)
                                        Note(tourText(i).second)
                                    } }
                                }
                                "app" -> Diagnostics(activity,snap,::child,::leave)
                                "pos" -> PositionScreen(activity, snap.data, id) { detail = null }
                                "trade" -> TradeScreen(activity, id) { detail = null }
                                "setup" -> SetupWizard(activity,shadow,::change) { detail = null }
                                "ai" -> AiScreen(activity) { detail = null }
                                "export" -> ExportScreen(activity,::leave)
                                "import" -> ImportScreen(activity,::leave)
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
                                Segments(if(LocalDisplay.current.english) listOf("Positions","History","Events") else ActivitySection.entries.map { it.label }, activitySection.ordinal) {
                                    activitySection = ActivitySection.entries[it]
                                }
                                when (activitySection) {
                                    ActivitySection.POSITIONS -> PositionsScreen(snap) { detail = "pos:$it" }
                                    ActivitySection.HISTORY -> TradesScreen(snap.data) { detail = "trade:$it" }
                                    ActivitySection.EVENTS -> Events(activity,snap.data,shadow,snap.log)
                                }
                            }
                            Tab.WALLET -> {
                                Segments(if(LocalDisplay.current.english) listOf("Overview","Strategies","Replay","Watched") else WalletSection.entries.map { it.label }, walletSection.ordinal) {
                                    walletSection = WalletSection.entries[it]
                                }
                                when (walletSection) {
                                    WalletSection.OVERVIEW -> PortfolioScreen(activity, ::showHistory) { detail = it }
                                    WalletSection.STRATEGIES -> Strategies(activity,shadow)
                                    WalletSection.REPLAY -> Replay(activity,shadow)
                                    WalletSection.WATCHED -> WatchListScreen(
                                        activity, snap.data, { walletSection = WalletSection.OVERVIEW },
                                    ) { detail = "watch:$it" }
                                }
                            }
                            Tab.SETTINGS -> SettingsScreen(shadow,snap) { detail = it }
                        }
                    }
                    if (touring) TourCard(tour, ::endTour, { tour-- }) { if (tour < TOUR.lastIndex) tour++ else endTour() }
                }
                if (detail != "setup") NavBar(tab, enabled = !touring) { tab = it; parent=null; detail = null }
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
private fun tourText(i:Int):Pair<String,String> = if(!LocalDisplay.current.english) TOUR[i].title to TOUR[i].message else when(i) {
    0 -> "Your portfolio at a glance" to "Check your PAPER balance, today's result and the equity chart."
    1 -> "Trading mode" to "Tap the mode after the tour. SHADOW simulates execution. LIVE stays locked."
    2 -> "Scanner" to "Review decisions, see why tokens failed and add them to your watchlist."
    3 -> "Open positions" to "The bar shows the distance to SL and TP. Tap a position for details."
    else -> "Stay in control" to "Pause entries to keep monitoring open positions. Stop ends monitoring too."
}

@Composable
private fun BoxScope.TourCard(step: Int, skip: () -> Unit, previous: () -> Unit, next: () -> Unit) {
    // przyciemnienie łapie dotknięcia, żeby nie klikać w ekran pod spodem
    Box(Modifier.matchParentSize().background(Color(0xB3000000)).clickable(remember { MutableInteractionSource() }, null) {})
    Column(Modifier.align(Alignment.BottomCenter).padding(16.dp)) {
        Panel {
            Note(bi("Krok ","Step ")+(step+1)+" / "+TOUR.size,Accent)
            LinearProgressIndicator(progress={ (step+1f)/TOUR.size },modifier=Modifier.fillMaxWidth().padding(vertical=8.dp))
            Text(tourText(step).first, fontSize = 20.compactSp, fontWeight = FontWeight.Bold)
            Text(tourText(step).second, modifier = Modifier.padding(vertical = 8.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                if (step > 0) TextButton(onClick = previous) { Text(bi("Wstecz","Back")) }
                TextButton(onClick = skip) { Text(bi("Pomiń","Skip")) }
                Button(onClick = next) { Text(if (step == TOUR.lastIndex) bi("Gotowe","Finish") else bi("Dalej","Next")) }
            }
        }
    }
}

@Composable
internal fun Header(running:Boolean,mode:String,open:()->Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal=16.dp).heightIn(min=56.dp),
        horizontalArrangement=Arrangement.spacedBy(7.dp),verticalAlignment=Alignment.CenterVertically) {
        Box(Modifier.size(28.dp).background(Accent,RoundedCornerShape(8.dp)),contentAlignment=Alignment.Center) {
            AppIcon("M7 16v-5M12 18V6M17 15V9",Bg)
        }
        Text("CryptoBot",fontSize=18.compactSp,fontWeight=FontWeight.Bold,modifier=Modifier.weight(1f),maxLines=1)
        val color = if (running) Plus else Muted
        Dot(color)
        Note(if(running) bi("Działa","Running") else bi("Stop","Stopped"),color)
        val modeColor = when(mode) { "shadow" -> Accent; "paused" -> Warning; else -> Paper }
        Box(Modifier.clickable(onClick=open).heightIn(min=46.dp),contentAlignment=Alignment.Center) {
            Text(mode.uppercase(),color=modeColor,fontSize=11.compactSp,fontWeight=FontWeight.Bold,
                modifier=Modifier.background(modeColor.copy(alpha=.12f),RoundedCornerShape(50))
                    .border(1.dp,modeColor.copy(alpha=.4f),RoundedCornerShape(50)).padding(horizontal=9.dp,vertical=5.dp))
        }
    }
}

@Composable
internal fun AppIcon(icon: String, color: Color, sizeDp: Int = 22) {
    val path = remember(icon) { PathParser().parsePathString(icon).toPath() }
    Canvas(Modifier.size(sizeDp.dp)) {
        scale(size.width / 24f, pivot = androidx.compose.ui.geometry.Offset.Zero) {
            drawPath(path, color, style = Stroke(1.8f, cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
    }
}

@Composable
internal fun NavBar(current: Tab, enabled: Boolean, select: (Tab) -> Unit) {
    HorizontalDivider(color = Line)
    Box(Modifier.fillMaxWidth().background(CardBg), contentAlignment = Alignment.Center) {
        BoxWithConstraints(Modifier.widthIn(max = 680.dp).fillMaxWidth()) {
            val paddingPx = with(LocalDensity.current) { 2.dp.roundToPx() }
            val navLabels = if(LocalDisplay.current.english) listOf("Home","Scanner","Activity","Wallet","Settings") else Tab.entries.map { it.label }
            val labelWidthPx = constraints.maxWidth / Tab.entries.size - 2 * paddingPx
            val labelSize = fittedLabelSize(
                navLabels, labelWidthPx, 12.compactSp, FontWeight.SemiBold,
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
                            navLabels[tab.ordinal], color = if (selected) Ink else Muted, fontSize = labelSize,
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
    val positions = snap.data?.optJSONArray("positions").objects()
    item { Dashboard(activity,snap.data,events,openWallet) }
    item {
        val paused = shadow.optJSONObject("config")?.optString("mode") == "paused"
        Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(10.dp)) {
            Button(onClick={ activity.toggle(snap.running) },modifier=Modifier.weight(1f).heightIn(min=48.dp),
                colors=ButtonDefaults.buttonColors(containerColor=if(snap.running) Minus else Accent,contentColor=Bg),
                shape=RoundedCornerShape(12.dp)) {
                Text(if(snap.running) bi("Zatrzymaj","Stop bot") else bi("Uruchom","Start bot"))
            }
            OutlinedButton(onClick={
                change(if (paused) JSONObject().put("revision",shadow.optLong("revision")).put("mode","paper")
                    else JSONObject().put("mode","paused"))
            },enabled=shadow.optBoolean("ok"),modifier=Modifier.weight(1f).heightIn(min=48.dp),
                shape=RoundedCornerShape(12.dp),contentPadding=PaddingValues(6.dp)) {
                Text(if(paused) bi("Wznów PAPER","Resume PAPER") else bi("Pauza wejść","Pause entries"))
            }
        }
        if(!snap.running && positions.isNotEmpty())
            Note(bi("Bot nie monitoruje otwartych pozycji.","The bot is not monitoring open positions."), Warning)
        Note(bi("Awaryjny stop · LIVE zablokowany","Emergency stop · LIVE locked"))
    }
    items(positions) { position -> PositionCard(position) { openPosition(position.getString("id")) } }
}

@Composable
private fun PositionsScreen(snap: Snapshot, open: (String) -> Unit) {
    Screen {
        val positions = snap.data?.getJSONArray("positions").objects()
        if (snap.data != null) {
            item {
                Panel {
                    val exposure = positions.sumOf { it.optDouble("usd",0.0) }
                    val net = if (positions.all { !it.isNull("pnl_pct") }) positions.sumOf { it.optDouble("usd") * it.optDouble("pnl_pct") / 100 } else null
                    MetricRow(bi("Otwarte","Open") to positions.size.toString(),bi("Ekspozycja","Exposure") to (quoteText(exposure)+" $"),
                        bi("Niezrealizowany","Unrealized") to (net?.let { money(it) } ?: "—"))
                    if (positions.isEmpty()) {
                        Note(bi("Brak otwartych pozycji.","No open positions."))
                    } else if (!snap.running) {
                        Note("Bot jest zatrzymany i nie monitoruje otwartych pozycji.", Warning)
                    }
                }
            }
            items(positions) { position ->
                PositionCard(position, showLevels = true) { open(position.getString("id")) }
            }
        } else if (snap.error == null) {
            item { Panel { Note(bi("Wczytywanie pozycji…","Loading positions…")) } }
        }
    }
}

@Composable
private fun PositionCard(position: JSONObject, showLevels: Boolean = false, open: () -> Unit) {
    Panel(open) {
        val pnl = position.num("pnl_pct")
        Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=Alignment.CenterVertically) {
            Symbol(position.label("name"))
            Column(Modifier.weight(1f)) {
                Text(position.label("name"),fontWeight=FontWeight.Bold)
                Note(listOfNotNull(position.num("age_min")?.let { ago((it*60).toLong()) },position.optString("arm")).joinToString(" · "))
            }
            Column(horizontalAlignment=Alignment.End) {
                if(pnl!=null) Text(money(position.optDouble("usd",0.0)*pnl/100),color=tint(pnl),fontWeight=FontWeight.Bold)
                Note(pctText(pnl),pnl?.let { tint(it) } ?: Muted)
            }
        }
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
            item { Panel { Note(bi("Wczytywanie historii…","Loading history…")) } }
            return@Screen
        }
        item { Chips(listOf(bi("Wynik","Result"),bi("Zyski","Wins"),bi("Straty","Losses")),result) { result = it } }
        item { Chips(listOf(bi("Wszystkie","All"))+arms.drop(1),arms.indexOf(arm)) { arm = arms[it] } }
        item { Chips(listOf(bi("Dziś","Today"), bi("7 dni","7 days"), bi("30 dni","30 days")), range) { range = it } }
        item {
            Panel {
                val sum=trades.sumOf { it.getDouble("pnl_usd") }
                val wins=trades.count { it.getDouble("pnl_usd")>0 }
                MetricRow(bi("Transakcje","Trades") to trades.size.toString(),
                    bi("Skuteczność","Win rate") to if(trades.isEmpty()) "—" else "%.1f%%".format(displayLocale,100.0*wins/trades.size),
                    bi("Wynik","Net PnL") to money(sum))
            }
        }
        if (trades.isEmpty()) item { Panel { Note(bi("Brak zamkniętych transakcji w tym okresie.","No closed trades in this period.")) } }
        items(trades) { t ->
            Panel({ open(t.getString("trade_id")) }) {
                val usd = t.getDouble("pnl_usd")
                Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=Alignment.CenterVertically) {
                    Symbol(t.label("name"),tint(usd))
                    Column(Modifier.weight(1f)) {
                        Text(t.label("name"),fontWeight=FontWeight.Bold)
                        Note(SimpleDateFormat(shortDate+" HH:mm",displayLocale).format(Date((t.getDouble("ts")*1000).toLong()))+" · "+t.label("reason"))
                    }
                    Column(horizontalAlignment=Alignment.End) {
                        Text(money(usd),color=tint(usd),fontWeight=FontWeight.Bold)
                        Note(pctText(t.num("pnl_pct")),tint(usd))
                    }
                }
            }
        }
    }
}

@Composable
internal fun SettingsScreen(shadow:JSONObject,snap:Snapshot,open:(String)->Unit) = Screen {
    item { Panel {
        Jump(bi("Handel","Trading"),bi("Tryb i kryteria gotowości","Mode and readiness"),shadow.optJSONObject("config")?.label("mode")?.uppercase().orEmpty()) { open("mode") }
        HorizontalDivider(color=Line)
        Jump(bi("Strategie i reguły","Strategy configuration"),bi("Wejścia, wyjścia, filtry","Entry, exit and filters")) { open("trading") }
        Jump(bi("Konfiguracja bota","Bot configuration"),bi("Praca w tle i limity","Runtime and limits"),if(snap.running) "ON" else "OFF") { open("runtime") }
        Jump(bi("Ryzyko i wykonanie","Risk & execution"),bi("Limity, opłaty i poślizg","Limits, fees and slippage"),"SHADOW") { open("risk") }
    } }
    item { Panel {
        Jump(bi("AI i uczenie maszynowe","AI & machine learning"),bi("Model, trening i skuteczność","Model, training and accuracy")) { open("model") }
        Jump(bi("Pamięć bota","Bot memory"),bi("Wzorce i ostrzeżenia","Patterns and warnings")) { open("lessons") }
        Jump(bi("Kopiuj","Copy trading"),bi("Lokalne sygnały i statystyki","Local signals and statistics"),"PAPER") { open("copyStats") }
        Jump(bi("Doradca AI","AI advisor")) { open("ai") }
        HorizontalDivider(color=Line)
        Jump(bi("Połączenia","Connections"),"Solana RPC · Jupiter · DexScreener · RugCheck") { open("connections") }
    } }
    item { Panel {
        SectionTitle(bi("Aplikacja","Application"))
        Jump(bi("Powiadomienia","Notifications")) { open("notifications") }
        Jump(bi("Wygląd","Appearance")) { open("appearance") }
        Jump(bi("Język","Language"),value=bi("PL","EN")) { open("language") }
        Jump(bi("Dane i diagnostyka","Data & diagnostics"),bi("Import, eksport i pamięć","Import, export and storage")) { open("app") }
        Jump(bi("O aplikacji","About")) { open("about") }
        Jump(bi("Samouczek","Tutorial")) { open("tutorial") }
        Jump(bi("Kreator konfiguracji","Setup wizard")) { open("setup") }
    } }
    item { Panel {
        val n=snap.log.count { " WARNING " in it }
        Jump(bi("Logi","Logs"),bi("Dziennik bota i systemu","Bot and system logs"),"WARN · "+n) { open("log") }
    } }
}

internal val PL = Locale("pl", "PL")
internal var displayLocale by mutableStateOf(PL)
internal val shortDate get() = if(displayLocale==PL) "dd.MM" else "MM/dd"
internal fun money(v: Double) = (if (v < 0) "−" else "+") + "%.2f $".format(displayLocale, abs(v))
@Composable
internal fun tint(v: Double) = if (v < 0) Minus else Plus
internal fun ago(seconds: Long) = when {
    seconds < 90 -> "$seconds s"
    seconds < 5400 -> "${seconds / 60} min"
    else -> "${seconds / 3600} h"
}

internal fun JSONArray?.objects(): List<JSONObject> = if (this == null) emptyList() else (0 until length()).map { getJSONObject(it) }
