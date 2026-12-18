package kr.kkudeok.app.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

object K {
    val Bg = Color(0xFFFFFFFF)
    val Gray = Color(0xFFF3F5F9)
    val BlueSoft = Color(0xFFEEF3FC)
    val Primary = Color(0xFF2563EB)
    val Dark = Color(0xFF181A1F)
    val Text2 = Color(0xFF4B5263)
    val Warn = Color(0xFFB45309)
    val WarnBg = Color(0xFFFFF4E5)
    val Danger = Color(0xFFB91C1C)
    val DangerBg = Color(0xFFFDECEC)
    val Ok = Color(0xFF15803D)
    val CardShape = RoundedCornerShape(22.dp)
}

@Composable
fun KkudeokTheme(content: @Composable () -> Unit) {
    val colors = lightColorScheme(
        primary = K.Primary, onPrimary = Color.White, background = K.Bg, surface = K.Bg,
        secondary = K.Dark, onSecondary = Color.White, surfaceVariant = K.Gray,
    )
    val base = Typography()
    val typo = Typography(
        headlineSmall = base.headlineSmall.copy(fontSize = 26.sp, fontWeight = FontWeight.Bold, lineHeight = 34.sp),
        titleLarge = base.titleLarge.copy(fontSize = 22.sp, fontWeight = FontWeight.Bold, lineHeight = 30.sp),
        titleMedium = base.titleMedium.copy(fontSize = 19.sp, fontWeight = FontWeight.SemiBold, lineHeight = 26.sp),
        bodyLarge = base.bodyLarge.copy(fontSize = 18.sp, lineHeight = 27.sp),
        bodyMedium = base.bodyMedium.copy(fontSize = 17.sp, lineHeight = 25.sp),
        labelLarge = base.labelLarge.copy(fontSize = 18.sp, fontWeight = FontWeight.Bold),
    )
    MaterialTheme(colorScheme = colors, typography = typo, content = content)
}

/** 모든 화면 공통: 상단 제목 + 한 줄 행동 안내 + 세로 스크롤(글꼴 확대에도 잘리지 않음) */
@Composable
fun ScreenScaffold(
    title: String,
    hint: String,
    onBack: (() -> Unit)? = null,
    trailing: @Composable (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(
        Modifier.fillMaxSize().background(K.Bg).systemBarsPadding().imePadding()
            .verticalScroll(rememberScrollState()).padding(horizontal = 18.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (onBack != null) {
                Text("‹ 뒤로", Modifier.clickable { onBack() }.padding(end = 12.dp, top = 6.dp, bottom = 6.dp),
                    fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
            }
            Text(title, style = MaterialTheme.typography.headlineSmall, modifier = Modifier.weight(1f))
            trailing?.invoke()
        }
        HintLine(hint)
        content()
        Spacer(Modifier.height(32.dp))
    }
}

@Composable
fun HintLine(text: String) {
    Text("👉 $text", color = K.Text2, style = MaterialTheme.typography.bodyMedium)
}

@Composable
fun PrimaryButton(text: String, enabled: Boolean = true, modifier: Modifier = Modifier, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled,
        modifier = modifier.fillMaxWidth().heightIn(min = 58.dp),
        shape = RoundedCornerShape(20.dp),
        colors = ButtonDefaults.buttonColors(containerColor = K.Primary),
    ) { Text(text, style = MaterialTheme.typography.labelLarge, textAlign = TextAlign.Center) }
}

@Composable
fun DarkButton(text: String, enabled: Boolean = true, modifier: Modifier = Modifier, onClick: () -> Unit) {
    Button(
        onClick = onClick, enabled = enabled,
        modifier = modifier.fillMaxWidth().heightIn(min = 58.dp),
        shape = RoundedCornerShape(20.dp),
        colors = ButtonDefaults.buttonColors(containerColor = K.Dark),
    ) { Text(text, style = MaterialTheme.typography.labelLarge, textAlign = TextAlign.Center) }
}

@Composable
fun GhostButton(text: String, enabled: Boolean = true, modifier: Modifier = Modifier, onClick: () -> Unit) {
    OutlinedButton(
        onClick = onClick, enabled = enabled,
        modifier = modifier.fillMaxWidth().heightIn(min = 52.dp),
        shape = RoundedCornerShape(20.dp),
        border = BorderStroke(1.5.dp, Color(0xFFCBD2E0)),
    ) { Text(text, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = K.Dark, textAlign = TextAlign.Center) }
}

@Composable
fun KCard(bg: Color = K.Gray, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier.fillMaxWidth().background(bg, K.CardShape).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp), content = content,
    )
}

@Composable
fun SectionTitle(text: String, ai: Boolean = false) {
    Text((if (ai) "✨ " else "") + text, style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(top = 8.dp))
}

/** 상태를 색뿐 아니라 글자로 표시 */
@Composable
fun Badge(text: String, color: Color = K.Primary, bg: Color = K.BlueSoft) {
    Text(text, color = color, fontSize = 15.sp, fontWeight = FontWeight.Bold,
        modifier = Modifier.background(bg, RoundedCornerShape(12.dp)).padding(horizontal = 10.dp, vertical = 4.dp))
}

@Composable
fun WarnBox(text: String) {
    Text("⚠ $text", color = K.Warn, style = MaterialTheme.typography.bodyMedium,
        modifier = Modifier.fillMaxWidth().background(K.WarnBg, RoundedCornerShape(16.dp)).padding(12.dp))
}

@Composable
fun Body(text: String, color: Color = Color.Unspecified, bold: Boolean = false) {
    Text(text, style = MaterialTheme.typography.bodyLarge, color = color, fontWeight = if (bold) FontWeight.Bold else null)
}

@Composable
fun Small(text: String, color: Color = K.Text2) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = color)
}

@Composable
fun Expandable(title: String, initiallyOpen: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    var open by rememberSaveable(title) { mutableStateOf(initiallyOpen) }
    Column(Modifier.fillMaxWidth()) {
        Text((if (open) "▾ " else "▸ ") + title, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = K.Primary,
            modifier = Modifier.fillMaxWidth().clickable { open = !open }.padding(vertical = 8.dp))
        if (open) Column(verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
    }
}

/** 큰 선택 버튼 묶음(입력 없이 답하기) */
@Composable
fun ChoiceGroup(options: List<String>, selected: String?, enabled: Boolean = true, onSelect: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        options.chunked(2).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                row.forEach { o ->
                    val sel = o == selected
                    Box(
                        Modifier.weight(1f).heightIn(min = 54.dp)
                            .background(if (sel) K.Primary else Color.White, RoundedCornerShape(18.dp))
                            .border(1.5.dp, if (sel) K.Primary else Color(0xFFCBD2E0), RoundedCornerShape(18.dp))
                            .clickable(enabled = enabled) { onSelect(o) }.padding(10.dp),
                        contentAlignment = Alignment.Center,
                    ) { Text((if (sel) "✓ " else "") + o, color = if (sel) Color.White else K.Dark, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center) }
                }
                if (row.size == 1) Spacer(Modifier.weight(1f))
            }
        }
    }
}

/** 허락 체크(기본 미체크) */
@Composable
fun ConsentCheck(text: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().background(if (checked) K.BlueSoft else K.Gray, RoundedCornerShape(18.dp))
            .clickable { onChange(!checked) }.padding(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(checked = checked, onCheckedChange = onChange)
        Text(text, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
    }
}

@Composable
fun LabeledValue(label: String, value: String?) {
    Column {
        Small(label)
        Body(value?.takeIf { it.isNotBlank() } ?: "확인 필요")
    }
}
