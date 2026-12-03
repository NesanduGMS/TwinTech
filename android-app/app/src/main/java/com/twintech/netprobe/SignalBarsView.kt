package com.twintech.netprobe

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View

/** Four rising bars, like the status-bar signal icon. [level] is 0..4. */
// A small custom drawing used on the "Signal" tile of the main screen.
class SignalBarsView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    // How many bars are lit (0 to 4). Changing it redraws the view (invalidate).
    var level = 0
        set(v) { field = v.coerceIn(0, 4); invalidate() }
    // Colour of the lit bars.
    var activeColor = Color.GREEN
        set(v) { field = v; invalidate() }
    // Colour of the unlit bars.
    var inactiveColor = Color.GRAY
        set(v) { field = v; invalidate() }

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rect = RectF()

    // Draws the 4 bars, each one taller than the last.
    override fun onDraw(canvas: Canvas) {
        val n = 4
        val gap = width * 0.12f
        // Width of one bar.
        val bw = (width - gap * (n - 1)) / n
        for (i in 0 until n) {
            // Bar 1 is 1/4 of the height, bar 4 is the full height.
            val h = height * (i + 1) / n.toFloat()
            val left = i * (bw + gap)
            rect.set(left, height - h, left + bw, height.toFloat())
            // Bars below the level are lit, the rest are grey.
            paint.color = if (i < level) activeColor else inactiveColor
            canvas.drawRoundRect(rect, bw / 3, bw / 3, paint)
        }
    }
}
