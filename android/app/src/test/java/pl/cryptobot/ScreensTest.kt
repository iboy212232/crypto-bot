package pl.cryptobot

import androidx.compose.foundation.layout.*
import androidx.compose.material3.Surface
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import java.io.File
import org.json.JSONObject
import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[34],qualifiers="w412dp-h915dp-mdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class ScreensTest {
    @get:Rule val compose = createAndroidComposeRule<androidx.activity.ComponentActivity>()

    private fun capture(name:String) {
        val target=File("build/reports/screens/$name.png")
        target.parentFile?.mkdirs()
        val bitmap=compose.runOnIdle {
            val root=compose.activity.window.decorView
            Bitmap.createBitmap(root.width,root.height,Bitmap.Config.ARGB_8888).also { root.draw(Canvas(it)) }
        }
        target.outputStream().use { assertTrue(bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG,100,it)) }
    }

    @Test fun settingsRouting() {
        var route=""
        compose.setContent {
            CryptoBotTheme(false, Display(english=true)) {
                Surface(Modifier.fillMaxSize()) {
                    SettingsScreen(JSONObject(),Snapshot(false,null,null,emptyList())) { route=it }
                }
            }
        }
        capture("settings")
        compose.onNodeWithText("Connections").performClick()
        compose.runOnIdle { assertEquals("connections",route) }
        compose.onNodeWithText("Language").performClick()
        compose.runOnIdle { assertEquals("language",route) }
    }

    @Test fun changeLanguageAndAppearance() {
        val activity=Robolectric.buildActivity(MainActivity::class.java).get()
        var appearance by mutableStateOf(false)
        compose.setContent {
            CryptoBotTheme(false,displaySettings(activity)) {
                Surface(Modifier.fillMaxSize()) {
                    if(appearance) Appearance(activity,0,{},{}) else Language(activity) {}
                }
            }
        }
        compose.onNodeWithText("English").performClick()
        compose.onNodeWithText("App language").assertIsDisplayed()
        capture("language")
        compose.runOnIdle { appearance=true }
        compose.onNodeWithText("USD").performClick()
        compose.runOnIdle { assertFalse(MainActivity.prefs(activity).getBoolean("solar",true)) }
        capture("appearance")
    }

    @Test fun scannerAndCostCards() {
        val token=JSONObject().put("symbol","TEST").put("stage","rejected").put("reason","Low liquidity")
            .put("age_min",12).put("liq_usd",4200).put("price",0.000123).put("vol_5m",250)
        compose.setContent {
            CryptoBotTheme(false,Display(english=true,still=true)) {
                Surface(Modifier.fillMaxSize()) {
                    Screen {
                        item { ScanOverview(null,150,"No scans yet") }
                        item { Panel { ScanRow(token) } }
                        item { TokenRules(token,JSONObject().put("min_liq",5000),null) }
                        item { ShadowSettlement(JSONObject().put("proceeds",11000000).put("cost",10000000).put("reason","TP")) }
                    }
                }
            }
        }
        compose.onNodeWithText("TEST").assertIsDisplayed()
        compose.onNodeWithText("0.001 SOL").assertExists()
        capture("decisions")
    }

    @Test fun dashboardAndNavigation() {
        var selected by mutableStateOf(Tab.START)
        val now=System.currentTimeMillis()/1000
        val points=JSONArray()
        repeat(30) { i -> points.put(JSONArray().put(now-3600*(30-i)).put(1200+i*4+(i%4)*7)) }
        val state=JSONObject().put("equity_usd",1320).put("today_usd",48).put("today_n",16).put("today_wins",10)
            .put("positions",JSONArray()).put("trades",JSONArray().put(JSONObject().put("name","Test token")
                .put("ts",now-120).put("pnl_usd",7.5).put("reason","TP")))
        val wallet=JSONObject().put("sol_usd",120).put("points",points)
        compose.setContent {
            CryptoBotTheme(false,Display(english=true)) {
                Surface(Modifier.fillMaxSize()) {
                    Column {
                        Header(true,"shadow") {}
                        Box(Modifier.weight(1f)) {
                            Screen { item { DashboardContent(state,wallet,JSONObject(),{},{}) } }
                        }
                        NavBar(selected,true) { selected=it }
                    }
                }
            }
        }
        compose.onNodeWithText("Portfolio value").assertIsDisplayed()
        capture("home")
        compose.onNodeWithText("Wallet").performClick()
        compose.runOnIdle { assertEquals(Tab.WALLET,selected) }
    }

    @Test fun readinessCannotSelectLive() {
        var payload:JSONObject?=null
        val state=JSONObject().put("config",JSONObject().put("mode","paper")).put("revision",7)
            .put("wallets",JSONArray().put(JSONObject().put("arm","momentum_fast").put("checks",JSONObject().put("limits",true))))
        compose.setContent {
            CryptoBotTheme(false,Display(english=true)) {
                Surface(Modifier.fillMaxSize()) { Readiness(state,false,{ payload=it },{}) }
            }
        }
        capture("readiness")
        compose.onNodeWithText("SHADOW").performClick()
        compose.runOnIdle {
            assertEquals("shadow",payload!!.getString("mode"))
            assertEquals(7,payload!!.getInt("revision"))
        }
        compose.onNodeWithText("LIVE").assertHasNoClickAction()
    }

    @Test fun alertsRespectQuietHours() {
        assertTrue(insideHours(0,1380,420))
        assertTrue(insideHours(1380,1380,420))
        assertFalse(insideHours(420,1380,420))
        val activity=Robolectric.buildActivity(MainActivity::class.java).get()
        val prefs=MainActivity.prefs(activity)
        recordAlert(prefs,"warnings","Test warning","Limit")
        compose.setContent {
            CryptoBotTheme(false,displaySettings(activity)) {
                Surface(Modifier.fillMaxSize()) { Inbox(activity) {} }
            }
        }
        compose.onNodeWithText("Test warning").assertIsDisplayed()
        capture("inbox")
    }

    @Test fun primaryRoutes() {
        val activity=Robolectric.buildActivity(FixtureActivity::class.java).get()
        MainActivity.prefs(activity).edit().putBoolean("tour_done",true).putInt("language",1).commit()
        compose.setContent { App(activity) }
        fun tap(name:String) = compose.onAllNodes(hasText(name) and hasClickAction()).onFirst().performClick()
        compose.onNodeWithText("Portfolio value").assertIsDisplayed()
        capture("dashboard")
        tap("Scanner")
        compose.onNodeWithText("TEST").assertExists()
        capture("scanner")
        tap("TEST")
        capture("candidate")
        tap("Watch token")
        tap("‹ Back")
        tap("Watchlist")
        capture("watchlist")
        tap("Rejected")
        compose.onNodeWithText("OTHER").assertExists()
        capture("rejected")
        tap("OTHER")
        capture("token")
        tap("Activity")
        capture("activity")
        tap("History")
        capture("history")
        tap("Test token")
        capture("trade")
        tap("‹ Back")
        tap("Events")
        capture("events")
        tap("Wallet")
        capture("wallet")
        tap("Strategies")
        capture("strategies")
        tap("momentum_fast")
        capture("strategy")
        tap("Replay")
        capture("simulation")
        tap("Settings")
        capture("configuration")
        tap("Strategy configuration")
        capture("trading")
        tap("Exit")
        compose.onNodeWithText("Stop loss (%)").assertIsDisplayed()
        capture("exit")
        tap("Settings")
        tap("Bot configuration")
        capture("runtime")
        tap("Settings")
        tap("Connections")
        capture("connections")
        tap("Settings")
        tap("Risk & execution")
        capture("risk")
        tap("Settings")
        tap("AI & machine learning")
        capture("model")
        tap("Settings")
        tap("Data & diagnostics")
        capture("diagnostics")
        tap("About")
        capture("about")
        tap("‹ Back")
        tap("Logs")
        capture("logs")
        compose.onNodeWithContentDescription("Back").performClick()
        tap("Tutorial")
        capture("tutorial")
        tap("Start tour")
        repeat(5) { i ->
            capture("tour"+(i+1))
            tap(if(i==4) "Finish" else "Next")
        }
    }
    @Test fun firstSetup() {
        val activity=Robolectric.buildActivity(FixtureActivity::class.java).get()
        var step=1
        compose.setContent {
            CryptoBotTheme(false,Display(english=true)) {
                Surface(Modifier.fillMaxSize()) {
                    SetupWizard(activity,JSONObject(activity.fixtureShadow()),{},{})
                }
            }
        }
        repeat(4) {
            capture("setup"+step)
            if(step<4) compose.onNodeWithText("Next").performScrollTo().performClick()
            step++
        }
    }

}

class FixtureActivity : MainActivity() {
    fun fixtureShadow()=JSONObject().put("config",JSONObject().put("mode","paper")).put("revision",1).toString()
    override suspend fun readApi(function:String,vararg args:String):String {
        val now=System.currentTimeMillis()/1000
        val prices=JSONArray()
        repeat(30) { i -> prices.put(JSONArray().put(now-1800+i*60).put(1000+i*4+(i%4)*7)) }
        val state=JSONObject().put("ok",true)
        when(function) {
            "log_tail" -> return java.time.LocalDate.now().toString()+" 12:00:00 INFO [scanner] Test scan"
            "trade" -> state.put("name","Test token").put("arm","momentum_fast").put("points",prices)
                .put("reason","TP").put("pnl_usd",8).put("pnl_pct",8).put("usd",100)
                .put("shadow",JSONObject().put("cost",1000000).put("proceeds",1080000).put("reason","target").put("prediction",8.5))
            "state" -> state.put("configured",true).put("positions",JSONArray()).put("equity_usd",1120)
                .put("today_n",1).put("today_wins",1).put("today_usd",8)
                .put("trades",JSONArray().put(JSONObject().put("trade_id","row").put("ts",now-60).put("name","Test token")
                .put("reason","TP").put("pnl_usd",8).put("pnl_pct",8).put("arm","momentum_fast")))
            "portfolio" -> state.put("points",prices).put("total_usd",1120).put("sol_usd",120).put("cash_usd",1120)
                .put("id","demo").put("name","Test").put("holdings",JSONArray()).put("operations",JSONArray())
            "shadow_state" -> state.put("config",JSONObject().put("mode","paper").put("amount",5000000)
                .put("reserve",20000000).put("daily",5000000).put("drawdown",5000000).put("loss",10000000)
                .put("position_loss",2000000).put("slip_bps",30).put("fee",10000).put("max_cost_bps",500)
                .put("cu",250000).put("ata",1).put("delay_ms",1500)).put("revision",1)
                .put("wallets",JSONArray().put(JSONObject().put("arm","momentum_fast").put("checks",JSONObject())
                .put("cash",101000000).put("net",1000000).put("equity",101000000).put("n",1).put("wins",1)
                .put("curve",JSONArray("[100000000,101000000]"))))
            "scanner" -> {
                val counters=JSONObject("""{"pools_fetched":24,"unique_tokens":10,"evaluated":9,"rejected":8,"shortlisted":1,"entered":0}""")
                state.put("summary",JSONObject().put("last_cycle",JSONObject().put("ts",now-30)).put("counters",counters))
                val events=JSONArray()
                for(name in listOf("TEST","OTHER")) {
                    val token=JSONObject().put("symbol",name).put("mint",name.repeat(8)).put("ts",now-30)
                        .put("age_min",12).put("liq_usd",4200).put("price",0.000123).put("vol_5m",250)
                    if(name=="TEST") token.put("stage","shortlisted") else token.put("stage","rejected").put("reason","Low liquidity")
                    events.put(token)
                }
                state.put("events",events).put("prices",prices)
            }
            "config" -> state.put("configured",true).put("min_liq","5000").put("max_age_h","6").put("min_age","10")
            "model" -> state.put("mode","shadow")
            "performance" -> state.put("arms",JSONObject())
            else -> error("Unexpected API call: "+function)
        }
        return state.toString()
    }
}
