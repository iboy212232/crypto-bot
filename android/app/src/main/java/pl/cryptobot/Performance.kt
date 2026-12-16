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

import androidx.compose.foundation.*
import androidx.compose.foundation.shape.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.sp
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.graphics.drawscope.Stroke
import java.util.Locale
import java.util.Date
import java.text.SimpleDateFormat
import android.content.SharedPreferences
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
internal fun Performance(activity:MainActivity, ml:Boolean=false, onlyArm:String?=null) {
    val data=phoneData(activity,"performance")
    val arms=data.optJSONObject("arms")
    val names=arms?.keys()?.asSequence()?.toList()?.sorted().orEmpty()
    var choice by rememberSaveable { mutableStateOf("") }
    val arm=onlyArm ?: choice.takeIf { it in names } ?: names.firstOrNull()
    val stats=arm?.let { arms?.optJSONObject(it) }
    Panel {
        SectionTitle(if(ml) bi("Trafność kierunku ML","ML direction accuracy") else bi("Rozliczenie kosztów","Cost breakdown"))
        Note("SHADOW · 30 "+bi("dni","days"))
        if(stats==null) {
            Note(if(data.optBoolean("ok")) bi("Brak zamknięć w tym okresie","No closes in this period") else data.problem())
            return@Panel
        }
        if(onlyArm==null) Chips(names,names.indexOf(arm)) { choice=names[it] }
        val count=stats.optInt("predictions")
        if(ml) {
            MetricRow(bi("Próbki","Samples") to count.toString(),bi("Trafione","Correct") to stats.label("hits"),
                bi("Trafność","Accuracy") to if(count>0) "%.1f%%".format(displayLocale,100.0*stats.optInt("hits")/count) else "—")
            if(count>1) PriceChart(stats.getJSONArray("accuracy"),emptyList(),emptyList(),::dateTick)
            Note(bi("Skumulowana zgodność znaku predykcji z wynikiem netto w wybranej strategii.",
                "Cumulative match between predicted direction and net outcome for this strategy."))
        } else {
            val costs=stats.getJSONObject("costs")
            val total=costs.optLong("total")
            Pair2(bi("Koszty","Costs"),sol(total),Ink,true)
            Note(bi("Z modelem kosztów","With cost model")+" · "+stats.label("modeled")+" / "+stats.label("n"))
            if(stats.optInt("modeled")>0) {
                val keys=listOf("base","priority","slip","tips","failed","close")
                val colors=listOf(Accent,Plus,Warning,paperBlue(),Minus,Muted)
                if(total>0) Row(Modifier.fillMaxWidth().padding(vertical=10.dp).height(12.dp).clip(CircleShape)) {
                    keys.forEachIndexed { index,key ->
                        val n=costs.optLong(key)
                        if(n>0) Box(Modifier.weight(n.toFloat()).fillMaxHeight().background(colors[index]))
                    }
                }
                val titles=listOf(bi("Sieć","Network"),bi("Priorytet","Priority"),bi("Poślizg","Slippage"),"Jito",bi("Nieudane","Failed"),bi("Zamknięcie","Closing"))
                keys.forEachIndexed { i,k ->
                    val n=costs.optLong(k)
                    LineItem(titles[i],if(total>0)"%.1f%%".format(displayLocale,100.0*n/total) else "—",sol(n),colors[i])
                }
                HorizontalDivider(color=Line)
                val gross=costs.optLong("gross")
                Pair2(bi("Brutto","Gross"),sol(gross))
                Pair2(bi("Netto","Net"),sol(gross-total),tint((gross-total).toDouble()),true)
                Note(bi("Zwrotny depozyt ATA nie wchodzi do kosztów.","Refundable ATA deposits are excluded."))
            }
            if(onlyArm!=null) {
                Pair2(bi("Maks. spadek","Max drawdown"),sol(stats.optLong("drawdown")))
                Pair2(bi("Średni wynik","Avg PnL"),sol(stats.optLong("net")/stats.getInt("n")))
            }
        }
    }
}

private fun dateTick(ts:Double) = SimpleDateFormat("dd.MM",PL).format(Date((ts*1000).toLong()))

@Composable
private fun paperBlue() = if(LocalLight.current) Color(0xFF155DB2) else Color(0xFF5AA8FF)

@Composable
internal fun ShadowSettlement(record:JSONObject) {
    val cost=record.getLong("cost")
    val pnl=record.getLong("proceeds")-cost
    Panel {
        SectionTitle(bi("Ta sama pozycja · SHADOW","Same position · SHADOW"))
        Pair2(bi("Netto","Net"),sol(pnl),tint(pnl.toDouble()),true)
        record.optJSONObject("costs")?.let { Costs(it) }
        record.num("prediction")?.let { prediction ->
            if(cost>0) Pair2(bi("ML / wynik","ML / actual"),pctText(prediction)+" / "+pctText(100.0*pnl/cost))
        }
        Note(bi("Wyjście · ","Exit · ")+record.label("reason"))
    }
}
