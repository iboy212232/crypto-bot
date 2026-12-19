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

import android.app.TimePickerDialog
import android.content.Intent
import android.provider.Settings
import java.time.LocalTime

internal fun insideHours(minutes:Int,from:Int,to:Int):Boolean =
    if(from<to) minutes in from until to else from>to && (minutes>=from || minutes<to)

@Synchronized
internal fun recordAlert(prefs:SharedPreferences,channel:String,title:String,body:String):Boolean {
    if(!prefs.getBoolean(channel,true)) return false
    val existing = JSONArray(prefs.getString("inbox","[]") ?: "[]")
    val rows = JSONArray().put(JSONObject().put("channel",channel).put("title",title.take(96))
        .put("body",body.take(260)).put("at",System.currentTimeMillis()))
    repeat(minOf(existing.length(),49)) { rows.put(existing.getJSONObject(it)) }
    prefs.edit().putString("inbox",rows.toString()).apply()
    return channel=="warnings" || !prefs.getBoolean("quiet",false) ||
        !insideHours(LocalTime.now().toSecondOfDay()/60,prefs.getInt("quietStart",1380),prefs.getInt("quietEnd",420))
}

@Composable
internal fun PrefToggle(prefs:SharedPreferences,key:String,title:String,sub:String="",default:Boolean=false) {
    var checked by remember(key) { mutableStateOf(prefs.getBoolean(key,default)) }
    Toggle(title,sub,checked) {
        checked=it
        prefs.edit().putBoolean(key,it).apply()
    }
}

@Composable
private fun HourPicker(activity: MainActivity,key:String,title:String,initial:Int) {
    val prefs=MainActivity.prefs(activity)
    var minutes by remember { mutableIntStateOf(prefs.getInt(key,initial)) }
    Jump(title,value="%02d:%02d".format(PL,minutes/60,minutes%60)) {
        TimePickerDialog(activity,{ _,h,m ->
            minutes=h*60+m
            prefs.edit().putInt(key,minutes).apply()
        },minutes/60,minutes%60,true).show()
    }
}

@Composable
internal fun Inbox(activity: MainActivity, back:()->Unit) {
    val prefs = MainActivity.prefs(activity)
    var raw by remember { mutableStateOf(prefs.getString("inbox","[]")) }
    var read by remember { mutableLongStateOf(prefs.getLong("read",0)) }
    DisposableEffect(prefs) {
        val listener=SharedPreferences.OnSharedPreferenceChangeListener { p,k -> if(k=="inbox") raw=p.getString(k,"[]") }
        prefs.registerOnSharedPreferenceChangeListener(listener)
        onDispose { prefs.unregisterOnSharedPreferenceChangeListener(listener) }
    }
    val entries=remember(raw) { JSONArray(raw ?: "[]").objects() }
    var expanded by rememberSaveable { mutableStateOf(false) }
    Screen {
        item { BackHeader(bi("Powiadomienia","Notifications"),back) }
        item { Panel {
            Pair2(bi("Ostatnie","Recent"), entries.count { it.optLong("at")>read }.toString(),Accent,true)
            if(entries.isEmpty()) Note(bi("Brak powiadomień","No alerts yet"))
            entries.take(if(expanded) 50 else 4).forEach {
                val at=it.optLong("at")
                LineItem(it.label("title"),it.label("body"),SimpleDateFormat("dd.MM HH:mm",PL).format(Date(at)),
                    if(at<=read) Muted else if(it.label("channel")=="warnings") Warning else Accent)
            }
            if(entries.size>4) TextButton(onClick={ expanded=!expanded }) { Text(if(expanded) bi("Zwiń","Less") else bi("Więcej","More")) }
        } }
        item { Panel {
            SectionTitle(bi("Typy alertów","Alert types"))
            PrefToggle(prefs,"trades",bi("Transakcje","Trades"),"PAPER · SHADOW",true)
            PrefToggle(prefs,"warnings",bi("Ryzyko i awarie","Risk and failures"),bi("Limity i problemy bota","Limits and bot issues"),true)
            PrefToggle(prefs,"scanner",bi("Skaner","Scanner"),bi("Obserwowane tokeny","Watched tokens"),true)
            Jump(bi("Ustawienia systemowe","System permissions")) {
                activity.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE,activity.packageName))
            }
        } }
        item { Panel {
            SectionTitle(bi("Godziny ciszy","Quiet hours"))
            PrefToggle(prefs,"quiet",bi("Wycisz zwykłe alerty","Mute non-critical"),bi("Nie dotyczy ostrzeżeń o ryzyku","Risk alerts bypass quiet hours"))
            HourPicker(activity,"quietStart",bi("Od","From"),1380)
            HourPicker(activity,"quietEnd",bi("Do","To"),420)
        } }
        item { Button(onClick={ read=System.currentTimeMillis();prefs.edit().putLong("read",read).apply() },
            modifier=Modifier.fillMaxWidth()) { Text(bi("Oznacz jako przeczytane","Mark all as read")) } }
    }
}

@Composable
internal fun Appearance(activity:MainActivity, theme:Int, setTheme:(Int)->Unit, back:()->Unit) {
    val prefs=MainActivity.prefs(activity)
    val d=LocalDisplay.current
    Screen {
        item { BackHeader(bi("Wygląd","Appearance"),back) }
        item { Panel {
            SectionTitle(bi("Motyw","Theme"))
            listOf(bi("Ciemny","Dark"),bi("Jasny","Light"),bi("Systemowy","System")).forEachIndexed { i,name ->
                Jump(name,value=if(i==theme) "●" else "○") { setTheme(i) }
            }
        } }
        item { Panel {
            SectionTitle(bi("Waluta salda PAPER","PAPER currency"))
            Chips(listOf("SOL","USD"),if(d.solar) 0 else 1) { prefs.edit().putBoolean("solar",it==0).apply() }
            Note(bi("Przeliczenie po bieżącym kursie. Bez kursu używamy USD.","Converted at the current rate. Falls back to USD."))
        } }
        item { Panel {
            SectionTitle(bi("Kolory wykresów","Chart colors"))
            Chips(listOf(bi("Zieleń / czerwień","Green / red"),bi("Błękit / bursztyn","Blue / amber")),if(d.accessible) 1 else 0) {
                prefs.edit().putBoolean("accessible",it==1).apply()
            }
            Pair2("+ 12.4%","− 3.8%",Minus)
            HorizontalDivider(color=Plus,thickness=3.dp)
        } }
        item { Panel {
            SectionTitle(bi("Wyświetlanie","Display"))
            PrefToggle(prefs,"compact",bi("Kompaktowe wpisy","Compact lists"))
            PrefToggle(prefs,"large",bi("Większy tekst","Larger text"),"+15%")
            PrefToggle(prefs,"still",bi("Ogranicz ruch","Reduce motion"),bi("Zatrzymuje radar","Stops the radar"))
        } }
    }
}

@Composable
internal fun Language(activity:MainActivity, back:()->Unit) {
    val prefs=MainActivity.prefs(activity)
    var index by remember { mutableIntStateOf(prefs.getInt("language",0)) }
    val locale = if(LocalDisplay.current.english) Locale.US else PL
    Screen {
        item { BackHeader(bi("Język","Language"),back) }
        item { Panel {
            SectionTitle(bi("Język aplikacji","App language"))
            listOf("Polski","English",bi("Jak w systemie","System default")).forEachIndexed { i,title ->
                Jump(title,listOf("PL","EN","SYS")[i],if(index==i) "●" else "○") {
                    index=i
                    prefs.edit().putInt("language",i).apply()
                }
            }
        } }
        item { Panel {
            SectionTitle(bi("Formaty","Formats"))
            Pair2(bi("Liczby","Numbers"),java.text.NumberFormat.getNumberInstance(locale).format(1234.56))
            Pair2(bi("Data","Date"),SimpleDateFormat(if(locale==PL)"dd.MM.yyyy" else "MM/dd/yyyy",locale).format(Date()))
            Note(bi("Komunikaty silnika i logi zachowują oryginalny język.","Engine messages and logs retain their original language."))
        } }
    }
}

@Composable
internal fun About(activity:MainActivity,snap:Snapshot,back:()->Unit) {
    val info = remember { activity.packageManager.getPackageInfo(activity.packageName,0) }
    val version = info.versionName ?: "—"
    val clip = androidx.compose.ui.platform.LocalClipboardManager.current
    Screen {
        item { BackHeader(bi("O aplikacji","About"),back) }
        item { Panel {
            SectionTitle("CryptoBot")
            Note("v"+version+" · "+activity.packageName)
            Pair2("Android",android.os.Build.VERSION.RELEASE)
            Pair2("ABI",android.os.Build.SUPPORTED_ABIS.first())
            Pair2(bi("Silnik","Engine"),if(snap.running) bi("Działa","Running") else bi("Zatrzymany","Stopped"))
            Pair2("Solana","mainnet-beta · quote")
            snap.data?.num("state_age")?.let { Pair2(bi("Ostatni zapis","Last update"),ago(it.toLong())) }
            Jump(bi("Kopiuj diagnostykę","Copy diagnostics")) {
                clip.setText(androidx.compose.ui.text.AnnotatedString("CryptoBot "+version+" / API "+android.os.Build.VERSION.SDK_INT+
                    " / "+android.os.Build.SUPPORTED_ABIS.first()+" / running="+snap.running))
            }
        } }
        item { Panel {
            SectionTitle(bi("Dane i działanie","Data and operation"))
            Note(bi("Symulacje PAPER i SHADOW nie wysyłają zleceń. Wynik historyczny nie gwarantuje przyszłych rezultatów.",
                "PAPER and SHADOW do not send orders. Past simulation results do not guarantee future returns."))
            Note(bi("Ustawienia i historia są na urządzeniu. Wyceny korzystają z zewnętrznych usług.",
                "Settings and history stay on this device. Quotes use external providers."))
            Note("Jetpack Compose · Chaquopy · Python · NumPy · pandas · scikit-learn")
        } }
    }
}

@Composable
internal fun Diagnostics(activity:MainActivity,snap:Snapshot,open:(String)->Unit,back:()->Unit) {
    val sizes by produceState<Pair<Long,Long>?>(null) {
        val totals=withContext(Dispatchers.IO) {
            activity.filesDir.walkTopDown().filter { it.isFile }.sumOf { it.length() } to activity.filesDir.usableSpace
        }
        value=totals
    }
    Screen {
        item { BackHeader(bi("Dane i diagnostyka","Data & diagnostics"),back) }
        item { Panel {
            Jump(bi("Wygląd","Appearance")) { open("appearance") }
            Jump(bi("Język","Language")) { open("language") }
            Jump(bi("Powiadomienia","Notifications")) { open("notifications") }
            Jump(bi("O aplikacji","About")) { open("about") }
            Jump(bi("Logi","Logs")) { open("log") }
            Jump(bi("Samouczek","Tutorial")) { open("tutorial") }
        } }
        item { Panel {
            SectionTitle(bi("Pamięć","Storage"))
            sizes?.let { (used,free) ->
                Pair2(bi("Dane aplikacji","App files"),android.text.format.Formatter.formatFileSize(activity,used))
                Pair2(bi("Dostępne","Free space"),android.text.format.Formatter.formatFileSize(activity,free))
            }
            Jump(bi("Eksportuj dane","Export data")) { open("export") }
            Jump(bi("Importuj dane","Import data")) { open("import") }
        } }
        item { Panel {
            SectionTitle(bi("Diagnostyka","Diagnostics"))
            Pair2(bi("Stan silnika","Engine"),if(snap.running) "ON" else "OFF")
            snap.log.lastOrNull { " ERROR " in it }?.let { Note(it.take(250),Warning) }
            Jump(bi("Otwórz logi","Open logs")) { open("log") }
        } }
    }
}
