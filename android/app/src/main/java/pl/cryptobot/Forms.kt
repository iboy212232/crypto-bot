package pl.cryptobot

import android.os.PowerManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.json.JSONObject

/** Wywołanie android_api w tle; błąd wraca jako {"ok": false, "message": ...}. */
internal suspend fun python(activity: MainActivity, function: String, vararg args: String): JSONObject =
    try {
        JSONObject(activity.readApi(function,*args))
    } catch (cancelled:kotlinx.coroutines.CancellationException) {
        throw cancelled
    } catch (e:Exception) {
        JSONObject().put("ok",false).put("message",e.message ?: "API").put("error",e.message ?: "API")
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
    val hot = form.changes.isNotEmpty() && form.changes.keys.all { it == "adaptive" || it.startsWith("use_") }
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
                val result = python(activity, if (hot) "save_switches" else "save", JSONObject(form.changes.toMap()).toString())
                busy = false
                if (!result.optBoolean("ok")) error = result.optString("message")
                else {
                    done()
                    if (!hot && BotService.running) activity.restartBot()
                }
            }
        },
    ) { Text(if (hot) bi("Zastosuj bez restartu","Apply without restart") else label) }
}

private fun restartLabel(label: String) = if (BotService.running) "$label i zrestartuj bota" else label

@Composable
private fun RpcFields(activity: MainActivity, form: Form) {
    val scope = rememberCoroutineScope()
    var status by remember { mutableStateOf<JSONObject?>(null) }
    val own = form.saved.optBoolean("own_rpc") && !form.flag("public_rpc")
    Field(form, "rpc_url", bi("Adres RPC Solany","Solana RPC address"), secret = true,
        hint = if (own) "Zapisany własny. Puste pole go nie zmienia." else "Publiczny bywa za wolny, lepszy własny z kluczem.")
    OutlinedButton(onClick = {
        status = null
        scope.launch { status = python(activity, "check_rpc", form.text("rpc_url")) }
    }, modifier = Modifier.fillMaxWidth()) { Text(bi("Sprawdź połączenie","Test connection")) }
    status?.let { Note(it.optString("message"), if (it.optBoolean("ok")) Plus else Minus) }
    if (own) TextButton(onClick = { form.changes["public_rpc"] = true; form.changes.remove("rpc_url") }) {
        Text(bi("Wróć do publicznego RPC","Use public RPC"))
    }
}

@Composable
private fun Amounts(form: Form) {
    Field(form, "trade_usd", bi("Kwota na pozycję (USD)","Position size (USD)"), number = true)
    Field(form, "demo_start", bi("Saldo startowe demo (USD)","Demo starting balance (USD)"), number = true)
}

@Composable
private fun Filters(form: Form) {
    Field(form, "min_age", bi("Min. wiek tokena (min)","Min age (min)"), number = true)
    Field(form, "max_age_h", bi("Maks. wiek tokena (godz.)","Max age (hours)"), number = true)
    Field(form, "max_open_arm", bi("Limit pozycji na strategię (1–100)","Positions per strategy (1–100)"), number = true)
    Field(form, "min_liq", bi("Min. płynność (USD)","Min liquidity (USD)"), number = true)
    Field(form, "scan_sec", bi("Skan nowych pul co (s)","Scan interval (s)"), number = true)
    Field(form, "risk_mult", bi("Max mnożnik ryzyka","Max risk multiplier"), number = true)
}

private fun androidx.compose.foundation.lazy.LazyListScope.form(content: @Composable ColumnScope.() -> Unit) =
    item { Column(verticalArrangement = Arrangement.spacedBy(10.compactDp), content = content) }

@Composable
internal fun TradingRules(activity:MainActivity, back:()->Unit) {
    val f=loadForm(activity)
    var section by rememberSaveable { mutableIntStateOf(0) }
    BackHeader(bi("Handel","Trading"),back)
    if(f==null) return
    Segments(listOf(bi("Wejścia","Entry"),bi("Wyjścia","Exit"),bi("Filtry","Filters")),section) { section=it }
    Screen {
        item { Panel {
            when(section) {
                0 -> {
                    SectionTitle(bi("Wielkość pozycji PAPER","PAPER sizing"))
                    Amounts(f)
                    Field(f,"max_position",bi("Maks. pozycja (USD, 0 = auto)","Max position (USD, 0 = auto)"),true)
                    Field(f,"risk_mult",bi("Mnożnik ryzyka","Risk multiplier"),true)
                }
                1 -> {
                    SectionTitle(bi("Reguły wyjścia","Exit rules"))
                    Note(bi("0 przywraca wartość strategii. Zmiany dotyczą kolejnych wejść.","0 restores strategy defaults. Changes apply to new entries."))
                    Field(f,"phone_tp","Take profit (%)",true)
                    Field(f,"phone_sl","Stop loss (%)",true)
                    Field(f,"phone_trail","Trailing stop (%)",true)
                    Field(f,"phone_minutes",bi("Limit czasu (min)","Time stop (min)"),true)
                }
                else -> {
                    SectionTitle(bi("Filtry tokenów","Token filters"))
                    Field(f,"min_age",bi("Minimalny wiek (min)","Min age (min)"),true)
                    Field(f,"max_age_h",bi("Maksymalny wiek (h)","Max age (h)"),true)
                    Field(f,"min_liq",bi("Minimalna płynność (USD)","Min liquidity (USD)"),true)
                    Field(f,"min_sells",bi("Sprzedaże 5 min (min. 3)","5m sells (min 3)"),true)
                    Field(f,"min_buyers",bi("Kupujący 5 min (min. 5)","5m buyers (min 5)"),true)
                }
            }
        } }
        if (section == 2) item { Panel {
            SectionTitle(bi("Zaawansowane · RugCheck","Advanced · RugCheck"))
            Note(bi("Włączony filtr blokuje wejście PAPER przy fladze danger. Wyłączenie pomija tylko ten sygnał.",
                "Enabled filters block PAPER entries on danger flags. Turning one off ignores only that signal."))
            for ((key, title, detail) in listOf(
                Triple("top10",bi("10 największych portfeli","Top 10 wallets"),bi("Ponad 70% podaży","Over 70% of supply")),
                Triple("single_holder",bi("Jeden portfel","Single holder"),bi("Około 40% podaży lub więcej","About 40% of supply or more")),
                Triple("high_ownership",bi("Koncentracja podaży","Concentration"),bi("Największe portfele mają ponad 80%","Largest holders own over 80%")),
                Triple("lp_unlocked",bi("Odblokowana płynność","Unlocked liquidity"),bi("Ryzyko wycofania płynności","Liquidity can be withdrawn")),
                Triple("low_liquidity",bi("Niska płynność","Low liquidity"),bi("Niezależnie od minimum USD","Separate from the USD minimum")),
                Triple("creator_history",bi("Historia twórcy","Creator history"),bi("Wcześniejszy rug pull","Previous rug pull")),
                Triple("symbol_mismatch",bi("Niezgodny symbol","Symbol mismatch"),bi("Rozbieżność symbolu tokena","Conflicting token symbols")),
                Triple("missing_metadata",bi("Brak metadanych","Missing metadata"),bi("Brak opisu tokena","Token metadata unavailable"))
            )) {
                val field = "block_" + key
                Toggle(title,detail,f.flag(field)) { f.changes[field]=it }
            }
        } }
        item { Panel {
            StrategyFields(f)
        } }
        item { SaveButton(activity,f,restartLabel(bi("Zapisz","Save")),back) }
    }
}

@Composable
internal fun RuntimeScreen(activity:MainActivity,snap:Snapshot,back:()->Unit) {
    val f=loadForm(activity)
    BackHeader(bi("Konfiguracja bota","Bot configuration"),back)
    if(f==null) return
    Screen {
        item { Panel {
            Pair2("CryptoBot",if(snap.running) bi("Działa","Running") else bi("Zatrzymany","Stopped"),if(snap.running) Plus else Muted,true)
            snap.data?.num("state_age")?.let { Note(bi("Ostatni zapis · ","Last update · ")+ago(it.toLong())) }
            Row(horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                Button(onClick={ activity.toggle(snap.running) }) { Text(if(snap.running) "Stop" else "Start") }
                OutlinedButton(enabled=snap.running,onClick={ activity.restartBot() }) { Text("Restart") }
            }
        } }
        item { Panel {
            SectionTitle(bi("Parametry","Runtime"))
            Field(f,"scan_sec",bi("Interwał skanowania (s)","Scan interval (s)"),true)
            Field(f,"max_open_arm",bi("Limit pozycji na strategię","Max open per strategy"),true)
            val allowed=activity.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(activity.packageName)
            if(allowed) Pair2(bi("Praca w tle","Background service"),"OK",Plus)
            else Jump(bi("Praca w tle","Background service"),bi("Ustawienia baterii","Battery settings")) { activity.askBatteryExemption() }
        } }
        item { Panel {
            SectionTitle(bi("Harmonogram","Schedule"))
            Note(bi("Poza tymi godzinami bot obsługuje tylko otwarte pozycje. Czas urządzenia.",
                "Outside this window only open positions are managed. Device time."))
            Field(f,"hour_from",bi("Od godziny (0–23)","From hour (0–23)"),true)
            Field(f,"hour_until",bi("Do godziny (0–24)","Until hour (0–24)"),true)
        } }
        item { SaveButton(activity,f,restartLabel(bi("Zapisz","Save")),back) }
    }
}

@Composable
internal fun Connections(activity:MainActivity,back:()->Unit) {
    val f=loadForm(activity)
    val prefs=MainActivity.prefs(activity)
    var report by remember { mutableStateOf(JSONObject(prefs.getString("services","{}") ?: "{}")) }
    val scope=rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    BackHeader(bi("Połączenia","Connections"),back)
    if(f==null) return
    val checks=report.optJSONArray("checks").objects()
    Screen {
        item { Panel {
            SectionTitle(bi("Usługi","Services"))
            if(checks.isNotEmpty()) Pair2(bi("Ostatni test","Last test"),checks.count { it.optBoolean("ok") }.toString()+" / "+checks.size)
            for(name in listOf("Solana RPC","Jupiter","DexScreener","RugCheck")) {
                val row=checks.find { it.label("name")==name }
                val ok=row?.optBoolean("ok")==true
                val latency=row?.optInt("ms") ?: 0
                LineItem(name,if(row==null) "—" else if(ok) "OK" else if(row.has("http")) "HTTP "+row.label("http")+" · "+bi("brak danych","unavailable") else bi("Brak odpowiedzi","No response"),
                    if(row==null) "—" else latency.toString()+" ms",
                    if(row==null) Muted else if(!ok) Minus else if(latency>1500) Warning else Plus)
            }
            Note(bi("Test zapisanych ustawień RPC oraz publicznych danych SOL. Nie sprawdza kluczy API.","Checks saved RPC and public SOL data. Does not verify API keys."))
            if(report.has("ok") && !report.optBoolean("ok")) Note(bi("Błąd testu","Test failed"),Minus)
            Button(enabled=!busy,onClick={
                busy=true
                scope.launch {
                    report=python(activity,"services")
                    if(report.optBoolean("ok")) prefs.edit().putString("services",report.toString()).apply()
                    busy=false
                }
            }) { Text(if(busy) "…" else bi("Testuj połączenia","Test all connections")) }
        } }
        item { Panel {
            SectionTitle("Solana RPC")
            RpcFields(activity,f)
        } }
        item { Panel {
            SectionTitle(bi("Klucze API","API keys"))
            Note(bi("Puste pole zachowuje zapisany klucz.","Leave blank to keep the stored key."))
            listOf("jupiter" to "Jupiter", "dexscreener_api_key" to "DexScreener", "rugcheck_api_key" to "RugCheck",
                "x_bearer_token" to "X Bearer Token").forEach { (key,label) ->
                Field(f,key,label,secret=true,hint=if(f.hasKey(key)) bi("Zapisany","Saved") else bi("Brak","Not set"))
            }
            Toggle(bi("Wymagaj weryfikacji X","Require X verification"),bi("Blokuje niezweryfikowane wejścia","Blocks unverified entries"),f.flag("x_verify_required")) { f.changes["x_verify_required"]=it }
        } }
        item { SaveButton(activity,f,restartLabel(bi("Zapisz","Save")),back) }
    }
}

@Composable
internal fun AiScreen(activity: MainActivity, back: () -> Unit) {
    val f = loadForm(activity)
    BackHeader(bi("Doradca AI","AI advisor"), back)
    if (f == null) return
    Screen {
        form {
            listOf(
                Triple("off", bi("Wyłączony","Off"), bi("Bot działa bez AI","Bot runs without AI")),
                Triple("shadow", "Shadow", bi("Tylko zapisuje opinie do testów","Records opinions only")),
                Triple("veto", "Veto", bi("Może zablokować wejście","May veto an entry")),
                Triple("helper", "Pomocnik", bi("Tylko odpowiada na pytania","Answers questions only")),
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
            Field(f, "ai_url", bi("Adres API","API address"), hint = "np. https://…/chat/completions")
            Field(f, "ai_key", bi("Klucz API","API key"), secret = true, hint = if (f.hasKey("ai_key")) "zapisany" else "nie ustawiony")
            Field(f, "ai_model", "Model")
            SaveButton(activity, f, restartLabel(bi("Zapisz","Save")), back)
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
            Note(bi("KROK $step Z 4","STEP $step OF 4"), Accent)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                repeat(4) { index ->
                    HorizontalDivider(Modifier.weight(1f), thickness = 3.dp, color = if (index < step) Accent else Line)
                }
            }
            Text(listOf(bi("Połączenie","Connection"), bi("Portfel demo","Demo wallet"), bi("Filtry","Filters"), bi("Praca w tle","Background service"))[step - 1], fontSize = 24.compactSp, fontWeight = FontWeight.Bold)
            when (step) {
                1 -> {
                    Note(bi("Połączenie do wycen. Handel rzeczywistymi środkami jest zablokowany.","Quote connection. Real trading is locked."))
                    RpcFields(activity, f)
                }
                2 -> {
                    ModePanel(shadow,BotService.running,change)
                    Note(bi("Zmiana trybu zapisuje się natychmiast. Kwoty niżej dotyczą PAPER.","Mode changes save immediately. Amounts below apply to PAPER."))
                    Field(f, "wallet_name", bi("Nazwa portfela","Wallet name"))
                    Amounts(f)
                }
                3 -> {
                    Note(bi("Niższe wartości to więcej wejść i większe ryzyko.","Lower limits may allow more entries and increase risk."))
                    Filters(f)
                }
                else -> {
                    Note(bi("Bez tego Android może uśpić bota.","Android may put the bot to sleep without this."))
                    val allowed = activity.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(activity.packageName)
                    Panel(if (allowed) null else ({ activity.askBatteryExemption() })) {
                        Pair2(bi("Bez oszczędzania baterii","Battery exemption"), if (allowed) bi("dozwolone","allowed") else bi("zezwól ›","allow ›"))
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.compactDp)) {
                if (step > 1) OutlinedButton(onClick = { step-- }, modifier = Modifier.weight(1f).heightIn(min = 52.dp)) { Text(bi("Wstecz","Back")) }
                if (step < 4) Button(onClick = { step++ }, modifier = Modifier.weight(1f).heightIn(min = 52.dp)) { Text(bi("Dalej","Next")) }
            }
            if (step == 4) SaveButton(activity, f, bi("Zapisz i zakończ","Save and finish"), done)
        }
    }
}

@Composable
private fun StrategyFields(f: Form) {
    SectionTitle(bi("Strategie","Strategies"))
    Toggle(bi("Tryb adaptacyjny","Adaptive mode"),bi("Automatyczny dobór strategii PAPER","Automatic PAPER strategy selection"),f.flag("adaptive")) {
        f.changes["adaptive"]=it
    }
    for (name in listOf("momentum_fast","momentum_slow","dip_after_pump","buy_flow")) {
        val key="use_"+name
        Toggle(name,bi("Nowe wejścia","New entries"),f.flag(key)) { f.changes[key]=it }
    }
}

@Composable
internal fun StrategySwitches(activity: MainActivity) {
    var revision by remember { mutableIntStateOf(0) }
    key(revision) {
        val form = loadForm(activity)
        if (form != null) Panel {
            if (!form.saved.has("adaptive")) {
                Note(bi("Nie udało się odczytać strategii","Could not load strategies"), Warning)
            } else {
                StrategyFields(form)
                Note(bi("Zmiany dotyczą nowych wejść PAPER. Bot odczytuje je co 5 s.",
                    "Changes affect new PAPER entries. The bot checks every 5 s."))
                if (form.changes.isNotEmpty()) SaveButton(activity, form, bi("Zastosuj","Apply")) { revision++ }
            }
        }
    }
}
