package kr.kkudeok.app.ui

import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import java.io.ByteArrayOutputStream

/** 서명 획(0..1 정규화 좌표). 화면 크기와 무관하게 녹화 프레임에도 같은 획을 그릴 수 있습니다. */
class SignatureState {
    val strokes = mutableStateListOf<List<Offset>>()
    var current by mutableStateOf<List<Offset>>(emptyList())
    val isEmpty: Boolean get() = strokes.isEmpty() && current.size < 2 || totalPoints() < 6

    fun totalPoints() = strokes.sumOf { it.size } + current.size
    fun clear() { strokes.clear(); current = emptyList() }
    fun snapshot(): List<List<Offset>> = strokes.toList() + if (current.isNotEmpty()) listOf(current) else emptyList()

    fun toPng(w: Int = 900, h: Int = 360): ByteArray {
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = android.graphics.Canvas(bmp)
        c.drawColor(android.graphics.Color.WHITE)
        val p = android.graphics.Paint().apply {
            color = android.graphics.Color.BLACK; strokeWidth = 7f; style = android.graphics.Paint.Style.STROKE
            isAntiAlias = true; strokeCap = android.graphics.Paint.Cap.ROUND; strokeJoin = android.graphics.Paint.Join.ROUND
        }
        snapshot().forEach { s ->
            if (s.size < 2) return@forEach
            val path = android.graphics.Path()
            path.moveTo(s[0].x * w, s[0].y * h)
            s.drop(1).forEach { path.lineTo(it.x * w, it.y * h) }
            c.drawPath(path, p)
        }
        return ByteArrayOutputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it); it.toByteArray() }
    }
}

@Composable
fun SignaturePad(state: SignatureState, modifier: Modifier = Modifier, enabled: Boolean = true, onStrokesChanged: (() -> Unit)? = null) {
    var size by remember { mutableStateOf(IntSize(1, 1)) }
    Canvas(
        modifier.fillMaxWidth().height(200.dp)
            .background(Color.White, RoundedCornerShape(20.dp))
            .border(2.dp, K.Primary, RoundedCornerShape(20.dp))
            .onSizeChanged { size = it }
            .pointerInput(enabled) {
                if (!enabled) return@pointerInput
                detectDragGestures(
                    onDragStart = { o -> state.current = listOf(norm(o, size)); onStrokesChanged?.invoke() },
                    onDrag = { ch, _ -> state.current = state.current + norm(ch.position, size); onStrokesChanged?.invoke() },
                    onDragEnd = { if (state.current.size > 1) state.strokes.add(state.current); state.current = emptyList(); onStrokesChanged?.invoke() },
                    onDragCancel = { state.current = emptyList(); onStrokesChanged?.invoke() },
                )
            }
    ) {
        val all = state.snapshot()
        all.forEach { s ->
            if (s.size < 2) return@forEach
            val path = Path()
            path.moveTo(s[0].x * this.size.width, s[0].y * this.size.height)
            s.drop(1).forEach { path.lineTo(it.x * this.size.width, it.y * this.size.height) }
            drawPath(path, Color.Black, style = Stroke(width = 6f, cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
    }
}

private fun norm(o: Offset, s: IntSize) = Offset((o.x / s.width.coerceAtLeast(1)).coerceIn(0f, 1f), (o.y / s.height.coerceAtLeast(1)).coerceIn(0f, 1f))
