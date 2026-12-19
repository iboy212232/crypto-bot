package pl.cryptobot

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.sp

internal val LocalLight = staticCompositionLocalOf { false }
private val LocalTextScale = staticCompositionLocalOf { 1f }
private val LocalSpacingScale = staticCompositionLocalOf { 1f }
private val StandardTypography = Typography()

internal val Int.compactSp: TextUnit
    @Composable get() = toFloat().scaledFont(LocalTextScale.current).sp

internal val Int.compactDp: Dp
    @Composable get() = dp * LocalSpacingScale.current

private fun Float.scaledFont(scale: Float) = (this * scale).coerceAtLeast(minOf(this, 12f))

@Composable
internal fun CryptoBotTheme(light: Boolean, options:Display, content: @Composable () -> Unit) {
    androidx.compose.runtime.SideEffect { displayLocale=if(options.english) java.util.Locale.US else PL }
    val screen = LocalConfiguration.current
    val width = screen.screenWidthDp.takeIf { it > 0 } ?: 480
    val height = screen.screenHeightDp.takeIf { it > 0 } ?: 900
    val widthFactor = ((width - 280) / 200f).coerceIn(0f, 1f)
    val heightFactor = ((height - 460) / 440f).coerceIn(0f, 1f)
    val scale = (0.85f + 0.15f * widthFactor) * if(options.large) 1.15f else 1f
    // Na niskich ekranach zwężamy odstępy, zachowując obszary dotyku.
    val spacing = 0.60f + 0.40f * minOf(widthFactor, heightFactor)
    val typography = remember(scale) {
        fun TextStyle.compact(): TextStyle {
            val size = fontSize.value.scaledFont(scale)
            return copy(fontSize = size.sp, lineHeight = lineHeight * (size / fontSize.value))
        }

        with(StandardTypography) {
            copy(
                displayLarge = displayLarge.compact(),
                displayMedium = displayMedium.compact(),
                displaySmall = displaySmall.compact(),
                headlineLarge = headlineLarge.compact(),
                headlineMedium = headlineMedium.compact(),
                headlineSmall = headlineSmall.compact(),
                titleLarge = titleLarge.compact(),
                titleMedium = titleMedium.compact(),
                titleSmall = titleSmall.compact(),
                bodyLarge = bodyLarge.compact(),
                bodyMedium = bodyMedium.compact(),
                bodySmall = bodySmall.compact(),
                labelLarge = labelLarge.compact(),
                labelMedium = labelMedium.compact(),
                labelSmall = labelSmall.compact(),
            )
        }
    }

    CompositionLocalProvider(LocalDisplay provides options, LocalLight provides light, LocalTextScale provides scale, LocalSpacingScale provides spacing) {
        MaterialTheme(
            typography = typography,
            colorScheme = (if (LocalLight.current) androidx.compose.material3.lightColorScheme() else darkColorScheme()).copy(
                primary = Accent, onPrimary = Bg, primaryContainer = AccentBg, onPrimaryContainer = Ink,
                secondaryContainer = AccentBg, onSecondaryContainer = Ink, background = Bg, onBackground = Ink,
                surface = Bg, surfaceVariant = Raised, onSurface = Ink, onSurfaceVariant = Muted,
                outline = Muted, outlineVariant = Line, error = Minus,
            ),
            content = content,
        )
    }
}
