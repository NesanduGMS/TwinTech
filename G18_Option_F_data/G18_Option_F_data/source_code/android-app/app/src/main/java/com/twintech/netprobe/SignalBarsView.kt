package com.twintech.netprobe

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View

/** Four rising bars, like the status-bar signal icon. [level] is 0..4. */
class SignalBarsView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    var level = 0
        set(v) { field = v.coerceIn(0, 4); invalidate() }
    var activeColor = Color.GREEN
        set(v) { field = v; invalidate() }
    var inactiveColor = Color.GRAY
        set(v) { field = v; invalidate() }

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rect = RectF()

    override fun onDraw(canvas: Canvas) {
        val n = 4
        val gap = width * 0.12f
        val bw = (width - gap * (n - 1)) / n
        for (i in 0 until n) {
            val h = height * (i + 1) / n.toFloat()
            val left = i * (bw + gap)
            rect.set(left, height - h, left + bw, height.toFloat())
            paint.color = if (i < level) activeColor else inactiveColor
            canvas.drawRoundRect(rect, bw / 3, bw / 3, paint)
        }
    }
}
