package org.pianojockl.komponist.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

private data class CatppuccinPalette(
    val base: Color,
    val mantle: Color,
    val crust: Color,
    val surface0: Color,
    val surface1: Color,
    val surface2: Color,
    val overlay0: Color,
    val text: Color,
    val subtext0: Color,
    val mauve: Color,
    val blue: Color,
    val pink: Color,
    val green: Color,
    val red: Color,
    val yellow: Color,
    val peach: Color,
)

private fun color(hex: Long): Color = Color(0xFF000000L or hex)

private val mocha = CatppuccinPalette(
    base = color(0x1E1E2E), mantle = color(0x181825), crust = color(0x11111B),
    surface0 = color(0x313244), surface1 = color(0x45475A), surface2 = color(0x585B70),
    overlay0 = color(0x6C7086), text = color(0xCDD6F4), subtext0 = color(0xA6ADC8),
    mauve = color(0xCBA6F7), blue = color(0x89B4FA), pink = color(0xF5C2E7),
    green = color(0xA6E3A1), red = color(0xF38BA8), yellow = color(0xF9E2AF),
    peach = color(0xFAB387),
)

private val macchiato = CatppuccinPalette(
    base = color(0x24273A), mantle = color(0x1E2030), crust = color(0x181926),
    surface0 = color(0x363A4F), surface1 = color(0x494D64), surface2 = color(0x5B6078),
    overlay0 = color(0x6E738D), text = color(0xCAD3F5), subtext0 = color(0xA5ADCB),
    mauve = color(0xC6A0F6), blue = color(0x8AADF4), pink = color(0xF5BDE6),
    green = color(0xA6DA95), red = color(0xED8796), yellow = color(0xEED49F),
    peach = color(0xF5A97F),
)

private val frappe = CatppuccinPalette(
    base = color(0x303446), mantle = color(0x292C3C), crust = color(0x232634),
    surface0 = color(0x414559), surface1 = color(0x51576D), surface2 = color(0x626880),
    overlay0 = color(0x737994), text = color(0xC6D0F5), subtext0 = color(0xA5ADCE),
    mauve = color(0xCA9EE6), blue = color(0x8CAAEE), pink = color(0xF4B8E4),
    green = color(0xA6D189), red = color(0xE78284), yellow = color(0xE5C890),
    peach = color(0xEF9F76),
)

private val latte = CatppuccinPalette(
    base = color(0xEFF1F5), mantle = color(0xE6E9EF), crust = color(0xDCE0E8),
    surface0 = color(0xCCD0DA), surface1 = color(0xBCC0CC), surface2 = color(0xACB0BE),
    overlay0 = color(0x9CA0B0), text = color(0x4C4F69), subtext0 = color(0x6C6F85),
    mauve = color(0x8839EF), blue = color(0x1E66F5), pink = color(0xEA76CB),
    green = color(0x40A02B), red = color(0xD20F39), yellow = color(0xDF8E1D),
    peach = color(0xFE640B),
)

private val appShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(22.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

@Composable
fun KomponistTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val palette = if (darkTheme) mocha else latte
    val onAccent = if (darkTheme) palette.crust else palette.base
    val scheme = if (darkTheme) {
        darkColorScheme(
            primary = palette.mauve,
            onPrimary = onAccent,
            primaryContainer = palette.surface1,
            onPrimaryContainer = palette.text,
            secondary = palette.blue,
            onSecondary = onAccent,
            secondaryContainer = palette.surface1,
            onSecondaryContainer = palette.text,
            tertiary = palette.pink,
            onTertiary = onAccent,
            background = palette.base,
            onBackground = palette.text,
            surface = palette.base,
            onSurface = palette.text,
            surfaceVariant = palette.surface0,
            onSurfaceVariant = palette.subtext0,
            error = palette.red,
            onError = palette.crust,
            errorContainer = palette.surface1,
            onErrorContainer = palette.red,
            outline = palette.overlay0,
            outlineVariant = palette.surface1,
            surfaceContainerLowest = palette.crust,
            surfaceContainerLow = palette.mantle,
            surfaceContainer = palette.mantle,
            surfaceContainerHigh = palette.surface0,
            surfaceContainerHighest = palette.surface1,
        )
    } else {
        lightColorScheme(
            primary = palette.mauve,
            onPrimary = onAccent,
            primaryContainer = palette.surface0,
            onPrimaryContainer = palette.text,
            secondary = palette.blue,
            onSecondary = onAccent,
            secondaryContainer = palette.surface0,
            onSecondaryContainer = palette.text,
            tertiary = palette.pink,
            onTertiary = onAccent,
            background = palette.base,
            onBackground = palette.text,
            surface = palette.base,
            onSurface = palette.text,
            surfaceVariant = palette.mantle,
            onSurfaceVariant = palette.subtext0,
            error = palette.red,
            onError = palette.crust,
            errorContainer = palette.surface0,
            onErrorContainer = palette.red,
            outline = palette.overlay0,
            outlineVariant = palette.surface1,
            surfaceContainerLowest = palette.base,
            surfaceContainerLow = palette.mantle,
            surfaceContainer = palette.mantle,
            surfaceContainerHigh = palette.surface0,
            surfaceContainerHighest = palette.surface1,
        )
    }
    MaterialTheme(
        colorScheme = scheme,
        shapes = appShapes,
        content = content,
    )
}
