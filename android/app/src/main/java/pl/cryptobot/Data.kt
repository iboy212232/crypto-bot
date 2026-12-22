package pl.cryptobot

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

private val CATEGORIES = listOf(
    "trades" to "Transakcje (CSV)", "pnl" to "PnL (wynik po dniach)", "memory" to "Pamięć (zdarzenia i lekcje)",
    "intel" to "Wywiad łańcuchowy (migawki)", "strategy" to "Inteligencja strategii (reżimy i rekomendacje)",
    "model" to "Model ML (tabela mnożników i raport)",
)
private const val MAX_IMPORT = 20L * 1024 * 1024

private fun date(ts: Double) = SimpleDateFormat("d.MM.yyyy HH:mm", PL).format(Date((ts * 1000).toLong()))

/** Kopiuje wybrany plik do pamięci apki; false, gdy za duży albo nie da się czytać. */
private suspend fun copyIn(activity: MainActivity, uri: Uri, target: File): Boolean = withContext(Dispatchers.IO) {
    runCatching {
        activity.contentResolver.openInputStream(uri)!!.use { input ->
            target.outputStream().use { output ->
                val buffer = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val n = input.read(buffer)
                    if (n < 0) break
                    total += n
                    check(total <= MAX_IMPORT)
                    output.write(buffer, 0, n)
                }
            }
        }
    }.isSuccess
}

@Composable
private fun CheckRow(label: String, checked: Boolean, note: String? = null, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, change, enabled = enabled)
        Column {
            Text(label)
            note?.let { Note(it) }
        }
    }
}

@Composable
internal fun ExportScreen(activity: MainActivity, back: () -> Unit) {
    var chosen by remember { mutableStateOf(CATEGORIES.map { it.first }.toSet()) }
    var message by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            val file = File(activity.cacheDir, "export.zip")
            val result = python(activity, "export_data", file.path, JSONArray(chosen.toList()).toString())
            val ok = result.optBoolean("ok") && withContext(Dispatchers.IO) {
                runCatching {
                    activity.contentResolver.openOutputStream(uri)!!.use { out -> file.inputStream().use { it.copyTo(out) } }
                }.isSuccess
            }
            file.delete()
            message = if (ok) "Zapisano, ${maxOf(1, result.getLong("bytes") / 1024)} KB" to true
            else "Nie udało się zapisać pliku. ${result.optString("error")}" to false
            busy = false
        }
    }
    BackHeader("Eksport", back)
    Screen {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                Note("Zapisuje jeden plik .zip. Kluczy, haseł i adresu RPC w nim nie ma.")
                Panel {
                    CATEGORIES.forEach { (key, label) ->
                        CheckRow(label, key in chosen) { chosen = if (it) chosen + key else chosen - key }
                    }
                }
                message?.let { Note(it.first, if (it.second) Plus else Minus) }
                Button(enabled = !busy && chosen.isNotEmpty(), modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                    save.launch("cryptobot-export-${SimpleDateFormat("yyyyMMdd-HHmm", PL).format(Date())}.zip")
                }) { Text(if (busy) bi("Zapisuję…","Saving…") else bi("Zapisz plik…","Save file…")) }
            }
        }
    }
}

@Composable
internal fun ImportScreen(activity: MainActivity, back: () -> Unit) {
    var preview by remember { mutableStateOf<JSONObject?>(null) }
    var chosen by remember { mutableStateOf(emptySet<String>()) }
    var message by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val file = remember { File(activity.cacheDir, "import.zip") }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        preview = null
        message = null
        scope.launch {
            val result = if (copyIn(activity, uri, file)) python(activity, "import_preview", file.path) else null
            if (result == null) message = "Nie można odczytać pliku albo jest większy niż 20 MB." to false
            else if (result.has("error")) message = "Odrzucony: ${result.getString("error")}" to false
            else {
                preview = result
                val found = result.getJSONObject("categories")
                // pamięć zmienia wejścia bota, więc trzeba ją zaznaczyć samemu
                chosen = found.keys().asSequence().filter { it != "memory" && found.getJSONObject(it).getInt("new") > 0 }.toSet()
            }
            busy = false
        }
    }
    BackHeader("Import", back)
    Screen {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                preview?.let { p ->
                    Panel {
                        Text("Plik sprawdzony, sumy się zgadzają", color = Plus)
                        p.num("date")?.let { Note("Z dnia ${date(it)}, źródło: ${p.optString("source")}") }
                    }
                    Note("Co dodać")
                    Panel {
                        val found = p.getJSONObject("categories")
                        CATEGORIES.filter { found.has(it.first) }.forEach { (key, label) ->
                            val c = found.getJSONObject(key)
                            CheckRow(label, key in chosen, "${c.getInt("total")} w pliku, ${c.getInt("new")} nowych", c.getInt("new") > 0) {
                                chosen = if (it) chosen + key else chosen - key
                            }
                        }
                        if (found.length() == 0) Note("Plik jest pusty.")
                    }
                    Note("Import tylko dodaje, powtórki pomija. PnL policzy się z transakcji. Saldo portfela demo się nie zmienia. Model wchodzi w trybie shadow. Pamięć wpływa na to, które wejścia bot bierze, więc dodawaj ją tylko z własnego pliku.")
                }
                if (preview == null && message == null) Note("Wybierz plik cryptobot-export-….zip.")
                message?.let { Note(it.first, if (it.second) Plus else Minus) }
                OutlinedButton(enabled = !busy, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                    pick.launch(arrayOf("application/zip", "application/octet-stream"))
                }) { Text(if (preview == null) bi("Wybierz plik…","Choose file…") else bi("Inny plik…","Another file…")) }
                if (preview != null) Button(enabled = !busy && chosen.isNotEmpty(), modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                    busy = true
                    scope.launch {
                        val result = python(activity, "import_apply", file.path, JSONArray(chosen.toList()).toString())
                        if (result.optBoolean("ok")) {
                            val added = result.getJSONObject("added")
                            message = "Dodano: " + CATEGORIES.filter { added.has(it.first) }
                                .joinToString { "${it.second.substringBefore(" (")} ${added.getInt(it.first)}" } to true
                            preview = null
                            file.delete()
                            // nowy model przełącza tryb na shadow, a bot czyta tryb tylko przy starcie
                            if (added.optInt("model") > 0 && BotService.running) activity.restartBot()
                        } else message = result.optString("message", result.optString("error")) to false
                        busy = false
                    }
                }) { Text(if (busy) bi("Importuję…","Importing…") else bi("Importuj","Import")) }
            }
        }
    }
}

@Composable
internal fun ModelScreen(activity: MainActivity, back: () -> Unit, open: (String) -> Unit) {
    var data by remember { mutableStateOf<JSONObject?>(null) }
    var message by remember { mutableStateOf<Pair<String, Boolean>?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { data = python(activity, "model") }
    fun run(function: String, vararg args: String, restart: Boolean) {
        busy = true
        scope.launch {
            val result = python(activity, function, *args)
            val text = result.optString("message", result.optString("error"))
            message = if (text.isEmpty()) null else text to result.optBoolean("ok")
            data = python(activity, "model")
            busy = false
            if (restart && result.optBoolean("ok") && BotService.running) activity.restartBot()
        }
    }
    val d = data
    BackHeader(bi("AI i uczenie maszynowe","AI & machine learning"), back)
    Screen {
        item { Performance(activity,ml=true) }
        if (d == null) item { Note(bi("Wczytywanie…","Loading…")) }
        else if (d.has("error")) item { Note("Nie można wczytać: ${d.getString("error")}", Minus) }
        else item {
            Column(verticalArrangement = Arrangement.spacedBy(10.compactDp)) {
                val mode = d.getString("mode")
                val p = d.optJSONObject("proposal")
                Panel {
                    Pair2(bi("Mnożniki wejść","Entry multipliers"), mode, Accent, true)
                    if (p == null) Note(bi("Nie ma jeszcze propozycji. Wytrenuj na danych z telefonu albo zaimportuj model.","No proposal yet. Train on device data or import a model."))
                    else {
                        Note("Propozycja z ${date(p.getDouble("ts")).substringBefore(" ")}, z ${p.getInt("n_train")} transakcji" +
                            if (p.getBoolean("imported")) ", z importu (liczb z testu nie da się tu sprawdzić)" else "")
                        p.num("delta_usd")?.let { Pair2(bi("Test poza próbą","Out-of-sample test"), money(it), tint(it)) }
                        p.num("delta_p05")?.let { Pair2(bi("Dolna granica (5%)","Lower bound (5%)"), money(it), tint(it)) }
                        p.num("positive_folds")?.let { Pair2(bi("Foldy na plus","Positive folds"), "%.0f%%".format(displayLocale, it * 100)) }
                        Pair2(bi("Komórki","Cells"), "${p.getInt("cells")}")
                    }
                }
                p?.getJSONArray("top")?.let { top ->
                    Note(bi("Najmocniejsze komórki","Strongest cells"))
                    Panel {
                        (0 until top.length()).forEach {
                            val cell = top.getJSONArray(it)
                            Pair2(cell.getString(0).replace("|", " · "), "×%.2f".format(displayLocale, cell.getDouble(1)))
                        }
                    }
                }
                Toggle(bi("Stosuj mnożniki","Apply multipliers"), bi("Tylko w trybie papier. Gdy wyniki spadną, sam wróci do neutralnych.","PAPER only. Multipliers revert to neutral if results deteriorate."), mode == "active") {
                    run("model_mode", if (it) "active" else "shadow", restart = true)
                }
                message?.let { Note(it.first, if (it.second) Plus else Minus) }
                Button(enabled = !busy, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), onClick = {
                    run("model_train", restart = false)
                }) { Text(if (busy) bi("Pracuję…","Working…") else bi("Wytrenuj na danych z telefonu","Train on device data")) }
                Row(horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
                    OutlinedButton(onClick = { open("export") }, modifier = Modifier.weight(1f)) { Text(bi("Eksportuj","Export")) }
                    OutlinedButton(onClick = { open("import") }, modifier = Modifier.weight(1f)) { Text(bi("Importuj","Import")) }
                }
            }
        }
    }
}
