package pl.cryptobot

import java.time.LocalDate

internal data class LogEntry(
    val date: LocalDate?, val time: String, val level: String, val module: String,
    val message: String, val raw: String,
) {
    fun matches(day: Int, today: LocalDate, moduleFilter: String, query: String): Boolean {
        val inRange = when (day) {
            0 -> date == today
            1 -> date == today.minusDays(1)
            2 -> date != null && date in today.minusDays(6)..today
            else -> true
        }
        return inRange && (moduleFilter.isEmpty() || module == moduleFilter) &&
            (query.isBlank() || raw.contains(query.trim(), true) || module.contains(query.trim(), true))
    }
}

private val header = Regex(
    """^(?:(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)(?:[,.]\d+)?\s+)?""" +
        """(INFO|WARN(?:ING)?|ERROR|CRITICAL|DEBUG)\s+(?:\[(scanner|executor|ml|rpc|risk|rugcheck|bot)]\s*)?(.*)$"""
)

// Older logs omit the module and shared bot functions use a generic tag.
private fun inferModule(text: String): String {
    val prefix = text.trimStart(' ', '[').lowercase()
    return when {
        prefix.startsWith("skan") || prefix.startsWith("scan") -> "scanner"
        prefix.startsWith("ml") -> "ml"
        prefix.startsWith("rpc") -> "rpc"
        prefix.startsWith("rugcheck") -> "rugcheck"
        prefix.startsWith("risk") || prefix.startsWith("ryzyko") -> "risk"
        prefix.startsWith("wejście") || prefix.startsWith("wyjście") -> "executor"
        else -> "bot"
    }
}

internal fun parseLogs(lines: List<String>): List<LogEntry> = buildList {
    var i = 0
    while (i < lines.size) {
        val start = i
        val match = header.matchEntire(lines[i++])?.groupValues
        val body = match?.get(5) ?: lines[start]
        val message = buildString {
            append(body)
            while (i < lines.size && !header.matches(lines[i]) &&
                (lines[i].startsWith(' ') || lines[i].startsWith("Traceback") ||
                    lines[i].substringBefore(':').endsWith("Error"))) {
                append('\n').append(lines[i++])
            }
        }
        val level = when (val severity = match?.get(3)) {
            "WARNING" -> "WARN"
            "CRITICAL" -> "ERROR"
            null -> "INFO"
            else -> severity
        }
        val day = match?.get(1)?.takeIf { it.isNotEmpty() }?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
        val time = match?.get(2).orEmpty().ifEmpty { "—" }
        val module = match?.get(4)?.takeUnless { it.isEmpty() || it == "bot" } ?: inferModule(body)
        add(LogEntry(day,time,level,module,message,lines.subList(start,i).joinToString("\n")))
    }
}.asReversed()
