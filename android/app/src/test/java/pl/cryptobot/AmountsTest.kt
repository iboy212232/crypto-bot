package pl.cryptobot

import org.junit.Assert.*
import org.junit.Test

class AmountsTest {
    @Test fun exactLamports() {
        assertEquals(1L, parseAmount(" 0,000000001 ",false))
        assertEquals(5000000L,parseAmount("0.005",false))
        assertEquals("-0.000000001 SOL",sol(-1))
        assertEquals(30L,parseAmount("30",true))
    }

    @Test fun neverRoundOrOverflow() {
        listOf("0.0000000001","-1","1e3","NaN","18446744073709551616","1,2.0").forEach {
            assertNull(parseAmount(it,false))
        }
        assertNull(parseAmount("3.5",true))
    }

    @Test fun sparseCandlesKeepOrderAndGaps() {
        val points = listOf(61L to 3.0,60L to 4.0,120L to Double.NaN,185L to 5.0)
        assertEquals(listOf(1L to listOf(4.0,3.0),3L to listOf(5.0)),candleBuckets(points,60))
    }

    @Test fun chartKeepsLatest48Intervals() {
        val buckets = candleBuckets((0L..100L).map { it to 1.0 },1)
        assertEquals(48,buckets.size)
        assertEquals(53L,buckets.first().first)
    }
}
