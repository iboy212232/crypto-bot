package pl.cryptobot

import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.font.FontFamily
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

import java.text.SimpleDateFormat
import java.util.Date

@Composable
internal fun Dashboard(activity: MainActivity, data: JSONObject?, events: () -> Unit, openWallet: () -> Unit) {
    val portfolio = phoneData(activity,"portfolio")
    val scan = phoneData(activity,"scanner","[]")
    DashboardContent(data,portfolio,scan,events,openWallet)
}

@Composable
internal fun DashboardContent(data:JSONObject?,portfolio:JSONObject,scan:JSONObject,events:()->Unit,openWallet:()->Unit) {
    val points = portfolio.optJSONArray("points")
    val equity = data?.num("equity_usd")
    val pnl = data?.num("today_usd")
    val count = data?.optInt("today_n") ?: 0
    val peak = points?.let { a -> (0 until a.length()).maxOfOrNull { a.getJSONArray(it).getDouble(1) } }
    Column(verticalArrangement=Arrangement.spacedBy(12.dp)) {
        Panel {
            Jump(bi("Wartość portfela","Portfolio value"),value="PAPER",click=openWallet)
            Text(equity?.let { amountInWallet(portfolio,it) } ?: "—",fontWeight=FontWeight.Bold,fontFamily=FontFamily.Monospace,fontSize=30.compactSp)
            if (pnl!=null && equity!=null) {
                val pct = if(equity>pnl) pctText(100*pnl/(equity-pnl)) else ""
                Note(bi("Dzisiaj  ","Today  ")+(if(pnl>0) "+" else "")+amountInWallet(portfolio,pnl)+"   "+pct,tint(pnl))
            }
            Spacer(Modifier.height(8.dp))
            if(points != null && points.length()>1) ValueChart(points) else Note(bi("Oczekiwanie na historię wartości","Waiting for portfolio history"))
        }
        Panel {
            MetricRow(bi("Trafność","Win rate") to if(count>0) "%.1f%%".format(displayLocale,100.0*data!!.getInt("today_wins")/count) else "—",
                bi("Transakcje","Trades") to count.toString(),
                bi("Otwarte","Open") to data?.optJSONArray("positions").objects().size.toString(),
                bi("Spadek","Drawdown") to if (peak!=null && peak>0 && equity!=null) pctText((equity/peak-1).coerceAtMost(0.0)*100) else "—")
        }
        Panel {
            Jump(bi("Aktywność bota","Bot activity"),value=bi("Wszystko","All events"),click=events)
            val timeline = (scan.optJSONArray("events").objects().take(6) + data?.optJSONArray("trades").objects().take(5))
                .sortedByDescending { it.optDouble("ts") }.take(5)
            if (timeline.isEmpty()) Note(bi("Brak zdarzeń","No events yet"))
            timeline.forEach { row ->
                val stage = row.optString("stage")
                val title = when(stage) {
                    "entered" -> bi("Wejście","Entered")
                    "shortlisted" -> bi("Kandydat","Qualified")
                    "rejected" -> bi("Odrzucony","Rejected")
                    else -> bi("Zamknięcie","Closed")
                }
                val time = (System.currentTimeMillis()/1000-row.optLong("ts")).coerceAtLeast(0)
                LineItem(title+" · "+row.optString("name",row.optString("symbol")), if(row.isNull("reason")) "" else row.label("reason").take(68),
                    ago(time),when(stage) { "rejected" -> Warning; "shortlisted" -> Accent; else -> tint(row.optDouble("pnl_usd",0.0)) })
            }
        }
    }
}

private data class Event(val ts: Double, val type: Int, val title:String, val description:String)

@Composable
internal fun Events(activity: MainActivity, data: JSONObject?, shadow: JSONObject, log:List<String>) {
    val scan = phoneData(activity,"scanner","[]")
    var filter by rememberSaveable { mutableStateOf(0) }
    val errors=remember(log) { parseLogs(log).filter { it.date!=null && (it.module=="risk" || it.level in listOf("WARN","ERROR")) }.take(100) }
    val events = buildList {
        errors.forEach { line ->
            val stamp=runCatching { line.date!!.atTime(java.time.LocalTime.parse(line.time)).atZone(java.time.ZoneId.systemDefault()).toEpochSecond() }.getOrNull()
            if(stamp!=null) add(Event(stamp.toDouble(),if(line.module=="risk") 4 else 5,line.module+" · "+line.level,line.message.take(200)))
        }
        scan.optJSONArray("events").objects().forEach {
            add(Event(it.optDouble("ts"),1,it.label("symbol") + " · " + it.label("stage"),it.label("reason")))
        }
        data?.optJSONArray("trades").objects().forEach {
            add(Event(it.optDouble("ts"),2,it.label("name"),it.label("reason") + " · " + money(it.optDouble("pnl_usd"))))
        }
        shadow.optJSONArray("history").objects().forEach {
            add(Event(it.optDouble("closed"),3,it.label("name") + " · " + it.label("arm"),it.label("reason") + " · " + sol(it.optLong("proceeds")-it.optLong("cost"))))
        }
    }.filter { filter == 0 || it.type == filter }.sortedByDescending { it.ts }
    Screen {
        item { Chips(listOf(bi("Wszystko","All"),bi("Skaner","Scanner"),"PAPER","SHADOW",bi("Ryzyko","Risk"),"System"), filter) { filter = it } }
        if (events.isEmpty()) item { Note(bi("Brak zdarzeń","No events")) }
        items(events) { e -> Panel {
            val color = when(e.type) { 4 -> Minus; 5 -> Warning; 1 -> Accent; else -> Ink }
            LineItem(e.title,if(e.description=="—") "" else e.description,
                SimpleDateFormat(shortDate+" HH:mm",displayLocale).format(Date((e.ts*1000).toLong())),color)
        } }
    }
}
