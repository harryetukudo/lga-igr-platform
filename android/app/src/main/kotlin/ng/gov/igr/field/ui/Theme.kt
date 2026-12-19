package ng.gov.igr.field.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

val Green = Color(0xFF0B5D3B)
val GoodGreen = Color(0xFF0A7D38)
val Danger = Color(0xFFB3261E)
val Warn = Color(0xFF8A5A00)

private val colors = lightColorScheme(
    primary = Green, onPrimary = Color.White, secondary = Color(0xFF3D6656),
    background = Color(0xFFF7F8F6), surface = Color.White, error = Danger,
)

// Large type: agents read the screen in sunlight, standing, often on small phones.
private val type = Typography(
    headlineSmall = TextStyle(fontSize = 22.sp, fontWeight = FontWeight.SemiBold),
    titleMedium = TextStyle(fontSize = 18.sp, fontWeight = FontWeight.SemiBold),
    bodyLarge = TextStyle(fontSize = 17.sp),
    bodyMedium = TextStyle(fontSize = 15.sp),
    labelLarge = TextStyle(fontSize = 17.sp, fontWeight = FontWeight.SemiBold),
)

@Composable
fun FieldTheme(content: @Composable () -> Unit) = MaterialTheme(colorScheme = colors, typography = type, content = content)
