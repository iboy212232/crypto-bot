package pl.cryptobot

import android.content.ClipData
import android.content.ClipboardManager
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.text.SimpleDateFormat
import java.util.Date
import org.json.JSONArray
import org.json.JSONObject

internal fun JSONObject.num(key: String): Double? = if (isNull(key)) null else getDouble(key)

internal fun clock(ts: Double): String = SimpleDateFormat("HH:mm", PL).format(Date((ts * 1000).toLong()))

private fun price(v: Double) = if (v >= 0.01) "%.4f".format(displayLocale, v) else "%.3g".format(displayLocale, v)

/** Linia ceny [ts, cena]; poziome linie przerywane (poziomy) i pionowe znaczniki (wejście, wyjście). */
@Composable
internal fun PriceChart(
    points: JSONArray, levels: List<Pair<Double, Color>>, marks: List<Double>, time: (Double) -> String = ::clock,
) {
    val data = (0 until points.length()).map { points.getJSONArray(it).let { p -> p.getDouble(0) to p.getDouble(1) } }
    if (data.size < 2) {
        Note(bi("Za mało punktów, żeby narysować wykres.","Not enough observations for a chart."))
        return
    }
    val t0 = data.first().first
    val t1 = data.last().first
    // poziom daleko od ceny nie może spłaszczyć wykresu do kreski
    val lo0 = data.minOf { it.second }
    val hi0 = data.maxOf { it.second }
    val near = levels.filter { it.first in (lo0 - (hi0 - lo0) * 2)..(hi0 + (hi0 - lo0) * 2) }
    val lo = minOf(lo0, near.minOfOrNull { it.first } ?: lo0)
    val hi = maxOf(hi0, near.maxOfOrNull { it.first } ?: hi0).let { if (it > lo) it else lo + 1 }
    val chartAccent = Accent
    val chartLine = Line
    val chartMuted = Muted
    Canvas(Modifier.fillMaxWidth().height(180.compactDp)) {
        fun x(t: Double) = ((t - t0) / maxOf(t1 - t0, 1.0) * size.width).toFloat()
        fun y(v: Double) = (size.height - (v - lo) / (hi - lo) * size.height).toFloat()
        for (row in 1..3) {
            val grid = size.height * row / 4
            drawLine(chartLine, Offset(0f, grid), Offset(size.width, grid), 1.dp.toPx())
        }
        val line = Path()
        data.forEachIndexed { index, (t, value) ->
            if (index == 0) line.moveTo(x(t), y(value)) else line.lineTo(x(t), y(value))
        }
        val area = Path().apply {
            addPath(line)
            lineTo(x(t1), size.height)
            lineTo(x(t0), size.height)
            close()
        }
        drawPath(area, Brush.verticalGradient(listOf(chartAccent.copy(alpha = 0.22f), chartAccent.copy(alpha = 0f))))
        val dash = PathEffect.dashPathEffect(floatArrayOf(12f, 10f))
        near.forEach { (v, color) -> drawLine(color, Offset(0f, y(v)), Offset(size.width, y(v)), 2f, pathEffect = dash) }
        marks.filter { it in t0..t1 }.forEach { drawLine(chartMuted, Offset(x(it), 0f), Offset(x(it), size.height), 2f) }
        drawPath(line, chartAccent, style = Stroke(2.dp.toPx()))
    }
    Row(Modifier.fillMaxWidth()) {
        Box(Modifier.weight(1f)) { Note(time(t0)) }
        Note(time(t1))
    }
}

@Composable
internal fun PositionLevels(position: JSONObject) {
    val entry = position.num("entry")
    val current = position.num("last")
    val stop = position.num("sl")
    val target = position.num("tp")
    val amount = position.num("usd")
    Spacer(Modifier.height(8.compactDp))
    HorizontalDivider(color = Line)
    Spacer(Modifier.height(8.compactDp))
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
        Column(Modifier.weight(1f)) {
            Note(bi("Wejście","Entry"))
            Text(entry?.let(::price) ?: "—")
        }
        Column(Modifier.weight(1f)) {
            Note(bi("Cena teraz","Current"))
            Text(current?.let(::price) ?: "—")
        }
        Column(Modifier.weight(1f)) {
            Note(bi("Kwota","Size"))
            Text(amount?.let { "%.2f $".format(displayLocale, it) } ?: "—")
        }
    }
    if (entry == null || current == null || stop == null || target == null || entry <= 0 ||
        stop >= entry || target <= entry
    ) return
    val chartRaised = Raised
    val chartPlus = Plus
    val chartMinus = Minus
    val chartMuted = Muted
    val chartInk = Ink
    Canvas(Modifier.fillMaxWidth().padding(top = 9.dp, bottom = 5.dp).height(12.dp)) {
        fun x(value: Double) = ((value - stop) / (target - stop)).coerceIn(0.0, 1.0).toFloat() * size.width
        val y = size.height / 2
        val start = Offset(x(entry), y)
        val now = Offset(x(current), y)
        drawLine(chartRaised, Offset(0f, y), Offset(size.width, y), 6.dp.toPx())
        drawLine(if (current >= entry) chartPlus else chartMinus, start, now, 6.dp.toPx())
        drawLine(chartMuted, Offset(start.x, 0f), Offset(start.x, size.height), 1.dp.toPx())
        drawCircle(chartInk, radius = 4.dp.toPx(), center = now)
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Note("SL %+.0f%%".format(displayLocale, (stop / entry - 1) * 100), Minus)
        Note("TP %+.0f%%".format(displayLocale, (target / entry - 1) * 100), Plus)
    }
}

@Composable
internal fun BackHeader(title: String, back: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(8.dp, 12.dp, 20.dp, 4.dp), verticalAlignment = Alignment.CenterVertically) {
        TextButton(onClick = back) { Text(bi("‹ Wstecz","‹ Back"), color = Accent) }
        Text(title, fontSize = 20.compactSp, fontWeight = FontWeight.Bold)
    }
}

@Composable
internal fun PositionScreen(activity: MainActivity, d: JSONObject?, id: String, back: () -> Unit) {
    val p = d?.getJSONArray("positions").objects().firstOrNull { it.getString("id") == id }
    BackHeader(p?.getString("name") ?: bi("Pozycja","Position"), back)
    if (p == null) {
        Screen { item { Note(bi("Ta pozycja jest już zamknięta. Znajdziesz ją w historii aktywności.","This position closed. Check Activity history.")) } }
        return
    }
    val entry = p.num("entry")
    val last = p.num("last")
    val pnl = p.num("pnl_pct")
    val usd = p.getDouble("usd")
    fun fromEntry(level: Double?) = if (level == null || entry == null || entry <= 0) "brak" else "%+.0f%%".format(displayLocale, (level / entry - 1) * 100)
    Screen {
        item {
            Panel {
                Text(pnl?.let { "%+.1f%%".format(displayLocale, it) } ?: "brak ceny", fontSize = 36.compactSp, fontWeight = FontWeight.Bold, color = pnl?.let { tint(it) } ?: Muted)
                if (pnl != null) Note("${money(usd * pnl / 100)} na %.0f $, niezrealizowane".format(displayLocale, usd))
            }
        }
        item {
            Panel {
                val levels = listOfNotNull(
                    entry?.let { it to Muted }, p.num("tp")?.let { it to Plus },
                    p.num("sl")?.let { it to Minus }, p.num("trail_stop")?.let { it to Ink },
                )
                PriceChart(p.getJSONArray("points"), levels, listOfNotNull(p.num("t0")))
            }
        }
        item {
            Panel {
                entry?.let { Pair2(bi("Cena wejścia","Entry price"), price(it)) }
                last?.let { Pair2(bi("Cena teraz","Current"), price(it)) }
                Pair2("Stop loss", fromEntry(p.num("sl")), Minus)
                Pair2("Take profit", fromEntry(p.num("tp")), Plus)
                p.num("trail_stop")?.let { Pair2("Trailing stop", fromEntry(it)) }
                p.num("liq")?.let { Pair2(bi("Płynność puli","Pool liquidity"), "%,.0f $".format(displayLocale, it)) }
                Pair2(bi("Strategia","Strategy"), p.getString("arm"))
            }
        }
        item {
            OutlinedButton(onClick = {
                activity.getSystemService(ClipboardManager::class.java)
                    .setPrimaryClip(ClipData.newPlainText("token", p.optString("mint")))
            }, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), enabled = !p.isNull("mint")) { Text(bi("Kopiuj adres tokena","Copy token address")) }
        }
    }
}

@Composable
internal fun TradeScreen(activity: MainActivity, id: String, back: () -> Unit) {
    var trade by remember(id) { mutableStateOf<JSONObject?>(null) }
    // pobranie wykresu idzie do sieci, więc raz na wejście, poza głównym wątkiem
    LaunchedEffect(id) {
        trade = python(activity,"trade",id)
    }
    val t = trade
    BackHeader(t?.optString("name").orEmpty().ifEmpty { "Transakcja" }, back)
    Screen {
        if (t == null) item { Note(bi("Wczytywanie wykresu…","Loading chart…")) }
        else if (t.has("error")) item { Note("Nie można wczytać: ${t.getString("error")}", Minus) }
        else {
            item {
                Panel {
                    val usd = t.num("pnl_usd") ?: 0.0
                    Text(money(usd), fontSize = 36.compactSp, fontWeight = FontWeight.Bold, color = tint(usd))
                    Note(bi("%+.0f%%, zamknięta: %s","%+.0f%% · Closed · %s").format(displayLocale, t.num("pnl_pct") ?: 0.0, t.optString("reason")))
                }
            }
            t.optJSONObject("shadow")?.let { paired -> item { ShadowSettlement(paired) } }
            item {
                Panel {
                    val levels = listOfNotNull(t.num("entry")?.let { it to Muted }, t.num("tp")?.let { it to Plus }, t.num("sl")?.let { it to Minus })
                    PriceChart(t.getJSONArray("points"), levels, listOfNotNull(t.num("entry_ts"), t.num("exit_ts")))
                }
            }
            item {
                Panel {
                    Pair2(bi("Portfel","Wallet"), "Demo (PAPER)")
                    t.num("entry_ts")?.let { Pair2(bi("Wejście","Entry"), "${clock(it)}, ${t.num("entry")?.let(::price) ?: "?"}") }
                    t.num("exit_ts")?.let { Pair2(bi("Wyjście","Exit"), "${clock(it)}, ${t.num("exit")?.let(::price) ?: "?"}") }
                    t.num("hold_min")?.let { Pair2(bi("Czas w pozycji","Duration"), "%.0f min".format(displayLocale, it)) }
                    t.num("usd")?.let { Pair2(bi("Kwota","Size"), "%.0f $".format(displayLocale, it)) }
                    t.num("peak_pct")?.let { Pair2(bi("Najwyżej po drodze","Peak gain"), "%+.0f%%".format(displayLocale, it)) }
                    Pair2(bi("Strategia","Strategy"), t.optString("arm"))
                }
            }
        }
    }
}
