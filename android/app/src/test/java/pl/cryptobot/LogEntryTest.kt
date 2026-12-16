package pl.cryptobot

import java.time.LocalDate
import org.junit.Assert.*
import org.junit.Test

class LogEntryTest {
    private val today = LocalDate.of(2026,12,16)

    @Test fun parsesSourceAndKeepsTracebackTogether() {
        val raw = listOf("2026-12-16 15:10:01,001 WARNING [rpc] slow",
            "2026-12-16 15:11:23,010 ERROR [executor] failed", "Traceback (most recent call last):",
            "  file", "ValueError: invalid")
        val rows = parseLogs(raw)
        assertEquals(2,rows.size)
        assertEquals("WARN",rows.last().level)
        assertEquals("executor",rows.first().module)
        assertEquals("15:11:23",rows.first().time)
        assertEquals(raw.drop(1).joinToString("\n"),rows.first().raw)
        assertTrue(rows.first().matches(0,today,"executor","INVALID"))
        assertFalse(rows.first().matches(0,today,"rpc",""))
    }

    @Test fun scannerFilterIncludesGenericBotScansAndPreservesSpecificTags() {
        val line = "2026-12-16 13:59:10,014 INFO [bot] Skan GeckoTerminal: pobrano 20 pul"
        val scan = parseLogs(listOf(line)).single()
        assertTrue(scan.matches(0,today,"scanner",""))
        assertEquals(line,scan.raw)
        assertEquals("rpc",parseLogs(listOf(line.replace("[bot]", "[rpc]"))).single().module)
        assertEquals("bot",parseLogs(listOf(line.substringBefore("Skan") + "RAPORT")).single().module)
    }

    @Test fun filtersOlderEntriesByLocalDate() {
        val row = parseLogs(listOf("2026-12-15 01:02:03 INFO Skan GeckoTerminal")).single()
        assertTrue(row.matches(1,today,"scanner",""))
        assertTrue(row.matches(2,today.plusDays(5),"",""))
        assertFalse(row.matches(2,today.plusDays(6),"",""))
        assertFalse(row.matches(0,today,"",""))
    }

    @Test fun preservesUndatedAndCriticalEntries() {
        val rows = parseLogs(listOf("ML: loaded", "CRITICAL [risk] limit"))
        assertEquals("ERROR",rows.first().level)
        assertTrue(rows.last().matches(3,today,"ml","loaded"))
        assertFalse(rows.last().matches(0,today,"",""))
    }
}
