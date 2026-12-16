package pl.cryptobot

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import java.text.SimpleDateFormat
import java.util.Date

/** Each candle contains only observations actually recorded by the local scanner. */
@Composable
internal fun ScanCandles(prices: JSONArray) {
    var interval by rememberSaveable { mutableStateOf(1) }
    Chips(listOf("1m","5m","15m","1h","4h"),interval) { interval = it }
    val seconds = listOf(60,300,900,3600,14400)[interval]
    val buckets = remember(prices,seconds) {
        candleBuckets(List(prices.length()) {
            val row = prices.getJSONArray(it)
            row.getLong(0) to row.getDouble(1)
        }, seconds)
    }
    if (buckets.isEmpty()) {
        Note(bi("Brak obserwacji ceny dla tego tokena","No price observations for this token"))
        return
    }
    val low = buckets.minOf { it.second.min() }
    val high = buckets.maxOf { it.second.max() }
    val up = Plus
    val down = Minus
    val grid = Line
    Note(bi("Min %.6g · maks %.6g","Min %.6g · max %.6g").format(displayLocale,low,high))
    Canvas(Modifier.fillMaxWidth().height(150.dp).padding(vertical=6.dp)) {
        fun y(price: Double) = if (high == low) size.height/2 else size.height*((high-price)/(high-low)).toFloat()
        val step = size.width/buckets.size
        val width = minOf(step*0.68f,14.dp.toPx())
        for (i in 0..4) drawLine(grid,Offset(0f,size.height*i/4),Offset(size.width,size.height*i/4))
        buckets.forEachIndexed { index, (_, samples) ->
            val x = step*(index+0.5f)
            val open = samples.first()
            val close = samples.last()
            val color = if (close >= open) up else down
            drawLine(color, Offset(x,y(samples.max())),Offset(x,y(samples.min())),1.dp.toPx())
            drawRect(color,Offset(x-width/2,y(maxOf(open,close))),Size(width,kotlin.math.abs(y(open)-y(close)).coerceAtLeast(2f)))
        }
    }
    val format = SimpleDateFormat(shortDate+" HH:mm",displayLocale)
    fun time(bucket: Long) = format.format(Date(bucket*seconds*1000L))
    Pair2(time(buckets.first().first),time(buckets.last().first))
    Note(bi("Próbki skanera · pominięto okresy bez obserwacji","Scanner samples · periods without observations omitted"))
}
