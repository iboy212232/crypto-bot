package pl.cryptobot

import java.math.BigDecimal

internal fun sol(value: Long) = BigDecimal.valueOf(value, 9).stripTrailingZeros().toPlainString() + " SOL"

private val decimal = Regex("[0-9]+([.][0-9]{1,9})?")

/** Never round a fee or position size when converting SOL into lamports. */
internal fun parseAmount(input: String, integer: Boolean): Long? {
    val text = input.trim().replace(',', '.')
    if (text.length > 22 || !decimal.matches(text)) return null
    return try {
        BigDecimal(text).movePointRight(if (integer) 0 else 9).longValueExact()
    } catch (e: ArithmeticException) {
        null
    }
}

internal fun candleBuckets(prices: List<Pair<Long,Double>>, seconds: Int): List<Pair<Long,List<Double>>> {
    require(seconds > 0)
    return prices.filter { it.second.isFinite() && it.second > 0 }
        .sortedBy { it.first }
        .groupBy({ it.first / seconds }, { it.second }).toList().takeLast(48)
}
