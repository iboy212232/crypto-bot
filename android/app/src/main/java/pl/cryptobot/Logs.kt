package pl.cryptobot

import android.content.ClipData
import android.content.ClipboardManager
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalDate

private val levels = listOf("", "INFO", "WARN", "ERROR", "DEBUG")
private val modules = listOf("Scanner", "Executor", "ML", "RPC", "Risk", "RugCheck", "Bot")


@Composable
private fun levelColor(level: String) = when (level) {
    "WARN" -> Warning
    "ERROR" -> Minus
    "INFO" -> if (LocalLight.current) Color(0xFF155DB2) else Color(0xFF5AA8FF)
    else -> Muted
}

@Composable
private fun LogPill(title: String, selected: Boolean, color: Color, select: () -> Unit) {
    val ink = if (selected && color == Muted) Accent else color
    Box(Modifier.heightIn(min = 36.dp).clickable(onClick = select), contentAlignment = Alignment.Center) {
        Text(title, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = ink,
            modifier = Modifier.background(if (selected) ink.copy(alpha = .13f) else Color.Transparent, CircleShape)
                .border(1.dp, ink.copy(alpha = if (selected) .6f else .32f), CircleShape)
                .padding(horizontal = 8.dp, vertical = 4.dp))
    }
}

@Composable
internal fun LogScreen(activity: MainActivity, snap: Snapshot, back: () -> Unit) {
    val periods = if(LocalDisplay.current.english) listOf("Today","Yesterday","7 days","All") else listOf("Dziś","Wczoraj","7 dni","Całość")
    val scope = rememberCoroutineScope()
    var query by rememberSaveable { mutableStateOf("") }
    var day by rememberSaveable { mutableIntStateOf(0) }
    var level by rememberSaveable { mutableStateOf("") }
    var module by rememberSaveable { mutableStateOf("") }
    var menu by remember { mutableStateOf(false) }
    val today = LocalDate.now()
    var entries by remember { mutableStateOf(emptyList<LogEntry>()) }
    LaunchedEffect(snap.log) {
        entries = withContext(Dispatchers.Default) { parseLogs(snap.log) }
    }
    val matches = remember(entries, day, today, module, query) {
        entries.filter { it.matches(day,today,module,query) }
    }
    val shown = remember(matches,level) { matches.filter { level.isEmpty() || it.level == level } }
    fun text() = shown.joinToString("\n") { it.raw }
    fun toast(message: String) = Toast.makeText(activity,message,Toast.LENGTH_SHORT).show()
    // Freeze the already redacted selection while the system picker is open.
    var pending by rememberSaveable { mutableStateOf<String?>(null) }
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/plain")) { uri ->
        val snapshot = pending
        pending = null
        if (uri != null && snapshot != null) scope.launch {
            val ok = withContext(Dispatchers.IO) {
                runCatching {
                    checkNotNull(activity.contentResolver.openOutputStream(uri,"wt")).bufferedWriter().use { it.write(snapshot) }
                }.isSuccess
            }
            toast(if (ok) "Zapisano logi" else "Nie udało się zapisać pliku")
        }
    }
    val shape = RoundedCornerShape(12.dp)
    val field = Modifier.heightIn(min = 44.dp).clip(shape).background(CardBg).border(1.dp,Line,shape)
    Column(Modifier.fillMaxSize().imePadding()) {
        Row(Modifier.fillMaxWidth().height(56.dp).padding(start = 4.dp,end = 16.dp),
            verticalAlignment = Alignment.CenterVertically) {
            val backLabel=bi("Wstecz","Back")
            IconButton(back, Modifier.semantics { contentDescription = backLabel }) {
                AppIcon("M15 5l-7 7 7 7", Ink)
            }
            Text(bi("Logi","Logs"), fontWeight = FontWeight.Bold, fontSize = 17.sp, modifier = Modifier.weight(1f))
            val active = snap.running && snap.error == null
            val status = if (active) Plus else Muted
            Box(Modifier.size(8.dp).background(status,CircleShape))
            Spacer(Modifier.width(6.dp))
            Text(if (snap.error != null) bi("Brak danych","No data") else if (active) "Live" else bi("Zatrzymany","Stopped"),
                color = status, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
        }
        Column(Modifier.fillMaxWidth().weight(1f).padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                levels.forEachIndexed { index, key ->
                    val count = if (index in 2..3) " · " + matches.count { it.level == key } else ""
                    val title = listOf(bi("Wszystkie","All"),"Info","Warn","Error","Debug")[index]
                    LogPill(title + count,level == key,if (index in 2..3) levelColor(key) else Muted) {
                        level = if (level == key) "" else key
                    }
                }
            }
            Row(Modifier.fillMaxWidth(),horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BasicTextField(query,{ query = it },Modifier.weight(1f).then(field)
                    .semantics { contentDescription = "Szukaj w logach" },singleLine = true,
                    textStyle = TextStyle(color = Ink,fontSize = 13.sp),cursorBrush = SolidColor(Accent),
                    decorationBox = { input ->
                        Row(Modifier.padding(horizontal = 12.dp),verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            AppIcon("M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",Muted,17)
                            Box(Modifier.weight(1f)) {
                                if (query.isEmpty()) Text(bi("Szukaj w logach","Search logs"),color = Muted,fontSize = 13.sp)
                                input()
                            }
                            if (query.isNotEmpty()) Text("×",Modifier.clickable { query = "" }.padding(4.dp))
                        }
                    })
                Box {
                    Row(field.clickable { menu = true }.padding(horizontal = 12.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Text(periods[day],fontSize = 13.sp,fontWeight = FontWeight.SemiBold)
                        AppIcon("M6 9l6 6 6-6",Ink,16)
                    }
                    DropdownMenu(menu,{ menu = false }) {
                        periods.forEachIndexed { i,title ->
                            DropdownMenuItem(text = { Text(title) }, onClick = { day = i; menu = false })
                        }
                    }
                }
            }
            Row(Modifier.horizontalScroll(rememberScrollState()),horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                modules.forEach { title ->
                    val key = title.lowercase()
                    LogPill(title,module == key,Muted) { module = if (module == key) "" else key }
                }
            }
            val card = RoundedCornerShape(16.dp)
            key(day,level,module,query) {
                LazyColumn(Modifier.weight(1f).fillMaxWidth().clip(card).background(CardBg).border(1.dp,Line,card),
                    contentPadding = PaddingValues(horizontal = 16.dp,vertical = 4.dp)) {
                    if (shown.isEmpty()) item {
                        Column(Modifier.padding(vertical = 14.dp)) {
                            Note(if (entries.isEmpty()) bi("Brak wpisów w dzienniku","No log entries") else bi("Brak wpisów dla tych filtrów","No matching entries"))
                            if (entries.isNotEmpty()) TextButton(onClick = { query = ""; day = 3; module = ""; level = "" }) {
                                Text(bi("Pokaż wszystkie","Show all"))
                            }
                        }
                    }
                    itemsIndexed(shown) { i,entry ->
                        if (i > 0) HorizontalDivider(color = Line)
                        Column(Modifier.fillMaxWidth().padding(vertical = 7.dp)) {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                val stamp = if (day > 1 && entry.date != null) entry.date.toString().drop(5) + " " + entry.time else entry.time
                                Text(stamp,color = Muted,fontFamily = FontFamily.Monospace,fontSize = 10.sp)
                                Text(entry.level,color = levelColor(entry.level),fontWeight = FontWeight.Bold,fontFamily = FontFamily.Monospace,fontSize = 10.sp)
                                Text(entry.module,color = Muted,fontFamily = FontFamily.Monospace,fontSize = 10.sp)
                            }
                            Text(entry.message,Modifier.padding(top = 2.dp),color = Ink,fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Medium,fontSize = 11.sp,lineHeight = 16.sp)
                        }
                    }
                }
            }
            Text(bi("Wpisy: ","Entries: ") + shown.size + bi(" · ostatnie 64 KiB logu"," · last 64 KiB of log"), Modifier.align(Alignment.CenterHorizontally),
                color = Muted,fontSize = 12.sp)
            Row(Modifier.fillMaxWidth().padding(bottom = 10.dp),horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                for (copy in listOf(true,false)) {
                    OutlinedButton(modifier = Modifier.weight(1f).heightIn(min = 48.dp),shape = shape,
                        border = BorderStroke(1.dp,Line),colors = ButtonDefaults.outlinedButtonColors(containerColor = Raised,contentColor = Ink),
                        enabled = shown.isNotEmpty() && pending == null,contentPadding = PaddingValues(6.dp),
                        onClick = {
                            if (copy) {
                                activity.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("Logi",text()))
                                toast("Skopiowano wpisy")
                            } else {
                                pending = text()
                                save.launch("cryptobot-" + today + ".txt")
                            }
                        }) {
                        AppIcon(if (copy) "M8 8h12v13H8zM4 16H3V3h12v2" else "M12 3v12M7 10l5 5 5-5M4 16v5h16v-5", Ink,17)
                        Spacer(Modifier.width(8.dp))
                        Text(if (copy) bi("Kopiuj","Copy") else bi("Eksportuj plik","Export file"),fontSize = 14.sp)
                    }
                }
            }
        }
    }
}
