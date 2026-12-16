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

import androidx.compose.animation.core.*

@Composable
internal fun Radar(active:Boolean) {
    val ink = if(active) Accent else Muted
    val phase = if (active && !LocalDisplay.current.still) {
        rememberInfiniteTransition(label="scan").animateFloat(0f,360f,
            infiniteRepeatable(tween(4200,easing=LinearEasing)),label="angle")
    } else null
    Canvas(Modifier.size(64.dp)) {
        val r = size.minDimension/2
        for(i in 1..3) drawCircle(ink.copy(alpha=.45f),r*i/3f,style=Stroke(1.dp.toPx()))
        drawLine(ink.copy(alpha=.25f),Offset(0f,r),Offset(2*r,r))
        drawLine(ink.copy(alpha=.25f),Offset(r,0f),Offset(r,2*r))
        val angle = phase?.value ?: 305f
        drawArc(ink.copy(alpha=.18f),angle-70,70f,true)
        val rad = Math.toRadians(angle.toDouble())
        drawLine(ink,center,center+Offset(kotlin.math.cos(rad).toFloat()*r,kotlin.math.sin(rad).toFloat()*r),2.dp.toPx())
        drawCircle(ink,3.dp.toPx(),Offset(r*.75f,r*.5f))
        drawCircle(ink,2.dp.toPx(),Offset(r*1.52f,r*1.2f))
    }
}

@Composable
internal fun ScanOverview(summary:JSONObject?, interval:Int, status:String) {
    val c = summary?.optJSONObject("counters")
    val ts = summary?.optJSONObject("last_cycle")?.num("ts")
    var now by remember { mutableLongStateOf(System.currentTimeMillis()/1000) }
    LaunchedEffect(ts) { while(true) { now=System.currentTimeMillis()/1000; delay(1000) } }
    val age = ts?.let { (now-it.toLong()).coerceAtLeast(0) }
    val remaining = age?.let { (interval-it).coerceAtLeast(0) }
    val running = BotService.running
    Panel {
        Row(horizontalArrangement=Arrangement.spacedBy(16.dp),verticalAlignment=Alignment.CenterVertically) {
            Radar(running)
            Column {
                SectionTitle(if(!running) bi("Skaner zatrzymany","Scanner stopped")
                    else if(summary?.optBoolean("stale")==true) bi("Dane nieaktualne","Stale data") else bi("Skaner aktywny","Scanner active"))
                Note(bi("Ostatni skan","Last scan")+" · "+(age?.let { ago(it) } ?: "—"))
                if(running && remaining!=null) Note(bi("Następny za ok. ","Next in ~")+"%02d:%02d".format(displayLocale,remaining/60,remaining%60),Accent)
            }
        }
        HorizontalDivider(Modifier.padding(vertical=12.dp),color=Line)
        if(c==null) Note(status) else {
            MetricRow(bi("Pule","Pools") to c.label("pools_fetched"),bi("Tokeny","Tokens") to c.label("unique_tokens"),bi("Ocenione","Evaluated") to c.label("evaluated"))
            Spacer(Modifier.height(10.dp))
            MetricRow(bi("Odrzucone","Rejected") to c.label("rejected"),bi("Kandydaci","Shortlisted") to c.label("shortlisted"),bi("Wejścia","Entered") to c.label("entered"))
        }
    }
}

@Composable
internal fun TokenRules(row:JSONObject,rules:JSONObject?,prices:JSONArray?) {
    Panel {
        SectionTitle(if(row.optString("stage")=="rejected") bi("Powód odrzucenia","Why it was rejected") else bi("Ocena tokena","Token assessment"))
        if(!row.isNull("reason")) Note(row.label("reason"), Warning)
        Note(bi("Porównanie z aktualnymi regułami","Compared with current rules"))
        val minLiq=rules?.num("min_liq")
        val minAge=rules?.num("min_age")
        val maxAge=rules?.num("max_age_h")
        fun status(value:Boolean?)=when(value) { true->"✓"; false->"×"; null->"—" }
        val liq = row.num("liq_usd")
        val age = row.num("age_min")
        if(minLiq!=null) Pair2(bi("Płynność","Liquidity")+" ≥ "+quoteText(minLiq)+" USD",status(liq?.let { it>=minLiq }))
        if(minAge!=null && maxAge!=null) Pair2(bi("Wiek","Age")+" · "+minAge.toInt()+" min – "+maxAge+" h",status(age?.let { it in minAge..(60*maxAge) }))
        Pair2(bi("Weryfikacja","Security"),row.label("security"))
        val mint = row.label("mint")
        if(mint!="—") {
            val clipboard = androidx.compose.ui.platform.LocalClipboardManager.current
            Jump(bi("Adres tokena","Contract"),mint,bi("Kopiuj","Copy")) { clipboard.setText(androidx.compose.ui.text.AnnotatedString(mint)) }
        }
        if(prices!=null && prices.length()>1) {
            val last = prices.getJSONArray(prices.length()-1)
            fun change(seconds:Int):String {
                val previous = (prices.length()-2 downTo 0).firstOrNull { last.getDouble(0)-prices.getJSONArray(it).getDouble(0)>=seconds } ?: return "—"
                val sample = prices.getJSONArray(previous)
                if (last.getDouble(0)-sample.getDouble(0)>seconds+180) return "—"
                return pctText((last.getDouble(1)/sample.getDouble(1)-1)*100)
            }
            MetricRow("≈ 5m" to change(300),"≈ 1h" to change(3600))
        }
    }
}
