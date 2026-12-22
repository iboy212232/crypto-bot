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

internal data class Display(
    val english:Boolean = false, val solar:Boolean = true, val accessible:Boolean = false,
    val large:Boolean = false, val compact:Boolean = false, val still:Boolean = false
)

internal val LocalDisplay = staticCompositionLocalOf { Display() }

@Composable
internal fun displaySettings(activity: MainActivity): Display {
    val prefs = MainActivity.prefs(activity)
    val systemEnglish = androidx.compose.ui.platform.LocalConfiguration.current.locales[0].language != "pl"
    fun read() = Display(
        when (prefs.getInt("language",0)) { 1 -> true; 2 -> systemEnglish; else -> false },
        prefs.getBoolean("solar",true), prefs.getBoolean("accessible",false),
        prefs.getBoolean("large",false),prefs.getBoolean("compact",false),prefs.getBoolean("still",false))
    var options by remember(systemEnglish) { mutableStateOf(read()) }
    DisposableEffect(prefs,systemEnglish) {
        val listener = SharedPreferences.OnSharedPreferenceChangeListener { _,_ -> options = read() }
        prefs.registerOnSharedPreferenceChangeListener(listener)
        onDispose { prefs.unregisterOnSharedPreferenceChangeListener(listener) }
    }
    return options
}

@Composable
internal fun bi(pl:String, en:String) = if (LocalDisplay.current.english) en else pl

@Composable
internal fun MetricRow(vararg pairs: Pair<String,String>) {
    Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(5.dp)) {
        pairs.forEach { (title,number) ->
            Column(Modifier.weight(1f)) {
                Text(title,color=Muted,fontSize=11.compactSp,maxLines=2,overflow=TextOverflow.Ellipsis)
                Text(number,color=when { number.startsWith("+")->Plus; number.startsWith("-") || number.startsWith("−")->Minus; else->Ink },
                    fontSize=13.compactSp,fontFamily=FontFamily.Monospace,fontWeight=FontWeight.Bold)
            }
        }
    }
}

@Composable
internal fun Dot(color: Color) = Box(Modifier.size(8.dp).background(color,CircleShape))

@Composable
internal fun Symbol(name:String,color:Color = Accent) {
    Box(Modifier.size(36.dp).background(color.copy(alpha=.14f),CircleShape),contentAlignment=Alignment.Center) {
        Text(name.trimStart('$').take(1).uppercase(),fontWeight=FontWeight.Bold,color=color,fontSize=16.sp)
    }
}

@Composable
internal fun LineItem(title:String, sub:String, trailing:String, color:Color, click:(()->Unit)?=null) {
    Row(Modifier.fillMaxWidth().then(if (click != null) Modifier.clickable(onClick=click) else Modifier)
        .padding(vertical=if (LocalDisplay.current.compact) 4.dp else 9.dp),
        horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=Alignment.CenterVertically) {
        Dot(color)
        Column(Modifier.weight(1f)) {
            Text(title,fontWeight=FontWeight.SemiBold,fontSize=14.compactSp,maxLines=2,overflow=TextOverflow.Ellipsis)
            if (sub.isNotBlank()) Note(sub)
        }
        Text(trailing,fontSize=12.compactSp,color=color,fontFamily=FontFamily.Monospace)
    }
}

@Composable
internal fun Jump(title:String, subtitle:String="", value:String="", click:()->Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick=click).heightIn(min=50.dp).padding(vertical=7.dp),
        horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title,fontWeight=FontWeight.SemiBold)
            if(subtitle.isNotEmpty()) Note(subtitle)
        }
        if(value.isNotEmpty()) Note(value,Accent)
        AppIcon("M9 5l7 7-7 7",Muted,17)
    }
}

internal fun pctText(value:Double?) = value?.takeIf { it.isFinite() }?.let { "%+.1f%%".format(displayLocale,it) } ?: "—"

internal fun quoteText(n:Double?):String = when {
    n == null || !n.isFinite() -> "—"
    n >= 1e6 -> "%.2fM".format(displayLocale,n/1e6)
    n >= 1000 -> "%.1fk".format(displayLocale,n/1000)
    else -> "%.2f".format(displayLocale,n)
}

@Composable
internal fun amountInWallet(d:JSONObject, amount:Double): String {
    val rate = d.num("sol_usd")
    return if(LocalDisplay.current.solar && rate != null && rate>0) "%.4f SOL".format(displayLocale,amount/rate)
        else "%.2f USD".format(displayLocale,amount)
}
