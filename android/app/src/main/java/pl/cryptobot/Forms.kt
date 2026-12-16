package pl.cryptobot

import android.os.PowerManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import com.chaquo.python.Python
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** Wywołanie android_api w tle; błąd wraca jako {"ok": false, "message": ...}. */
internal suspend fun python(activity: MainActivity, function: String, vararg args: String): JSONObject =
    withContext(Dispatchers.IO) {
        try {
            BotService.startPython(activity)
            JSONObject(Python.getInstance().getModule("android_api").callAttr(function, activity.filesDir.absolutePath, *args).toString())
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("message", e.message).put("error", e.message)
        }
    }

/** Formularz: wartości z config() i osobno to, co użytkownik zmienił (tylko to zapisujemy). */
private class Form(val saved: JSONObject) {
    val changes = mutableStateMapOf<String, Any>()
    fun text(key: String) = (changes[key] ?: saved.optString(key)).toString()
    fun flag(key: String) = (changes[key] as? Boolean) ?: saved.optBoolean(key)
    fun hasKey(key: String) = saved.optJSONObject("keys")?.optBoolean(key) == true
}

@Composable
private fun loadForm(activity: MainActivity): Form? {
    var form by remember { mutableStateOf<Form?>(null) }
    LaunchedEffect(Unit) { form = Form(python(activity, "config")) }
    return form
}

@Composable
private fun Field(form: Form, key: String, label: String, number: Boolean = false, secret: Boolean = false, hint: String? = null) {
    OutlinedTextField(
        value = if (secret) (form.changes[key] ?: "").toString() else form.text(key),
        onValueChange = { form.changes[key] = it },
        label = { Text(label) },
        supportingText = hint?.let { { Text(it) } },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = when {
            number -> KeyboardType.Decimal
            secret -> KeyboardType.Password
            else -> KeyboardType.Text
        }),
        visualTransformation = if (secret) PasswordVisualTransformation() else VisualTransformation.None,
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
internal fun Toggle(label: String, note: String, checked: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(label)
            Note(note)
        }
        Switch(checked, change)
    }
}

/** Zapis; gdy bot działa, restart, bo czyta ustawienia tylko przy starcie. */
@Composable
private fun SaveButton(activity: MainActivity, form: Form, label: String, done: () -> Unit) {
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    error?.let { Note(it, Minus) }
    Button(
        enabled = !busy,
        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
        onClick = {
            busy = true
            scope.launch {
                val result = python(activity, "save", JSONObject(form.changes.toMap()).toString())
                busy = false
                if (!result.optBoolean("ok")) error = result.optString("message")
                else {
                    done()
                    if (BotService.running) activity.restartBot()
                }
            }
        },
    ) { Text(label) }
}

private fun restartLabel(label: String) = if (BotService.running) "$label i zrestartuj bota" else label

@Composable
private fun RpcFields(activity: MainActivity, form: Form) {
    val scope = rememberCoroutineScope()
    var status by remember { mutableStateOf<JSONObject?>(null) }
    val own = form.saved.optBoolean("own_rpc") && !form.flag("public_rpc")
    Field(form, "rpc_url", "Adres RPC Solany", secret = true,
        hint = if (own) "Zapisany własny. Puste pole go nie zmienia." else "Publiczny bywa za wolny, lepszy własny z kluczem.")
    OutlinedButton(onClick = {
        status = null
        scope.launch { status = python(activity, "check_rpc", form.text("rpc_url")) }
    }, modifier = Modifier.fillMaxWidth()) { Text("Sprawdź połączenie") }
    status?.let { Note(it.optString("message"), if (it.optBoolean("ok")) Plus else Minus) }
    if (own) TextButton(onClick = { form.changes["public_rpc"] = true; form.changes.remove("rpc_url") }) {
        Text("Wróć do publicznego RPC")
    }
}

@Composable
private fun Amounts(form: Form) {
    Field(form, "trade_usd", "Kwota na pozycję (USD)", number = true)
    Field(form, "demo_start", "Saldo startowe demo (USD)", number = true)
}

@Composable
private fun Filters(form: Form) {
    Field(form, "min_age", "Min. wiek tokena (min)", number = true)
    Field(form, "max_age_h", "Maks. wiek tokena (godz.)", number = true)
    Field(form, "max_open_arm", "Limit pozycji na strategię (1–100)", number = true)
    Field(form, "min_liq", "Min. płynność (USD)", number = true)
    Field(form, "scan_sec", "Skan nowych pul co (s)", number = true)
    Field(form, "risk_mult", "Max mnożnik ryzyka", number = true)
}

private fun androidx.compose.foundation.lazy.LazyListScope.form(content: @Composable ColumnScope.() -> Unit) =
    item { Column(verticalArrangement = Arrangement.spacedBy(10.compactDp), content = content) }

@Composable
internal fun ConfigScreen(activity: MainActivity, back: () -> Unit) {
    val f = loadForm(activity)
    BackHeader("Konfiguracja bota", back)
    if (f == null) return
    Screen {
        form {
            Note("Połączenie")
            RpcFields(activity, f)
            Note("Kwoty")
            Amounts(f)
            Field(f, "max_position", "Max pozycja (USD, 0 = auto)", number = true)
            Note("Filtry")
            Filters(f)
            SaveButton(activity, f, restartLabel("Zapisz"), back)
        }
    }
}

@Composable
internal fun KeysScreen(activity: MainActivity, back: () -> Unit) {
    val f = loadForm(activity)
    BackHeader("Klucze API", back)
    if (f == null) return
    Screen {
        form {
            Note("Wszystkie są opcjonalne. Puste pole nie zmienia zapisanego klucza.")
            listOf("jupiter" to "Jupiter", "dexscreener_api_key" to "DexScreener", "rugcheck_api_key" to "RugCheck",
                "x_bearer_token" to "X (Twitter) Bearer Token").forEach { (key, label) ->
                Field(f, key, label, secret = true, hint = if (f.hasKey(key)) "zapisany" else "nie ustawiony")
            }
            Toggle("Wymagaj weryfikacji X", "Blokuje wejścia bez niej", f.flag("x_verify_required")) { f.changes["x_verify_required"] = it }
            SaveButton(activity, f, restartLabel("Zapisz"), back)
        }
    }
}

@Composable
internal fun AiScreen(activity: MainActivity, back: () -> Unit) {
    val f = loadForm(activity)
    BackHeader("Doradca AI", back)
    if (f == null) return
    Screen {
        form {
            listOf(
                Triple("off", "Wyłączony", "Bot działa bez AI"),
                Triple("shadow", "Shadow", "Tylko zapisuje opinie do testów"),
                Triple("veto", "Veto", "Może zablokować wejście"),
                Triple("helper", "Pomocnik", "Tylko odpowiada na pytania"),
            ).forEach { (value, label, note) ->
                Panel({ f.changes["ai_mode"] = value }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        RadioButton(f.text("ai_mode") == value, { f.changes["ai_mode"] = value })
                        Column {
                            Text(label)
                            Note(note)
                        }
                    }
                }
            }
            Field(f, "ai_url", "Adres API", hint = "np. https://…/chat/completions")
            Field(f, "ai_key", "Klucz API", secret = true, hint = if (f.hasKey("ai_key")) "zapisany" else "nie ustawiony")
            Field(f, "ai_model", "Model")
            SaveButton(activity, f, restartLabel("Zapisz"), back)
        }
    }
}

@Composable
internal fun SetupWizard(activity: MainActivity, shadow: JSONObject, change: (JSONObject) -> Unit, done: () -> Unit) {
    val f = loadForm(activity)
    var step by remember { mutableStateOf(1) }
    // przy pierwszym uruchomieniu nie ma dokąd wrócić
    BackHandler { if (step > 1) step-- else if (f?.saved?.optBoolean("configured") == true) done() }
    if (f == null) return
    Screen {
        form {
            Note("KROK $step Z 4", Accent)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                repeat(4) { index ->
                    HorizontalDivider(Modifier.weight(1f), thickness = 3.dp, color = if (index < step) Accent else Line)
                }
            }
            Text(listOf("Połączenie", "Portfel demo", "Filtry", "Praca w tle")[step - 1], fontSize = 24.compactSp, fontWeight = FontWeight.Bold)
            when (step) {
                1 -> {
                    Note("Połączenie do wycen. Handel rzeczywistymi środkami jest zablokowany.")
                    RpcFields(activity, f)
                }
                2 -> {
                    ModePanel(shadow,BotService.running,change)
                    Note("Zmiana trybu zapisuje się natychmiast. Kwoty niżej dotyczą PAPER.")
                    Field(f, "wallet_name", "Nazwa portfela")
                    Amounts(f)
                }
                3 -> {
                    Note("Niższe wartości to więcej wejść i większe ryzyko.")
                    Filters(f)
                }
                else -> {
                    Note("Bez tego Android może uśpić bota.")
                    val allowed = activity.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(activity.packageName)
                    Panel(if (allowed) null else ({ activity.askBatteryExemption() })) {
                        Pair2("Bez oszczędzania baterii", if (allowed) "dozwolone" else "zezwól ›")
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
                if (step > 1) OutlinedButton(onClick = { step-- }, modifier = Modifier.weight(1f).heightIn(min = 52.dp)) { Text("Wstecz") }
                if (step < 4) Button(onClick = { step++ }, modifier = Modifier.weight(1f).heightIn(min = 52.dp)) { Text("Dalej") }
            }
            if (step == 4) SaveButton(activity, f, "Zapisz i zakończ", done)
        }
    }
}
