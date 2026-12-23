package app.luminux.android

import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import kotlin.math.*
import kotlin.random.Random

/** A resolution-independent dusk panorama for the sample desktop. */
@Composable
fun Landscape(modifier: Modifier) {
    Canvas(modifier) {
        val w = size.width
        val h = size.height
        val random = Random(72)
        drawRect(Brush.verticalGradient(listOf(Color(0xFF37307C), Color(0xFF8267D7),
            Color(0xFFFFABAC), Color(0xFFFFCE9B)), endY = h * .63f))
        repeat(48) {
            drawCircle(Color.White.copy(alpha = random.nextFloat() * .62f + .18f),
                w * (.0007f + random.nextFloat() * .0017f),
                Offset(w * random.nextFloat(), h * random.nextFloat() * .32f))
        }
        val sun = Offset(w * .71f, h * .335f)
        val radius = min(w,h) * .115f
        drawCircle(Brush.radialGradient(listOf(Color(0x99FFBB91), Color.Transparent),
            sun, radius * 2.8f), radius * 2.8f, sun)
        drawCircle(Color(0xFFFFEAC8),radius,sun)
        fun ridge(color: Long, vararg heights: Float) {
            val path = Path().apply {
                moveTo(0f, h)
                heights.forEachIndexed { i, y -> lineTo(w * i / heights.lastIndex, h * y) }
                lineTo(w,h)
                close()
            }
            drawPath(path, Color(color))
        }
        ridge(0xFF9A67B6,.28f,.38f,.36f,.45f,.41f,.48f,.53f,.47f,.42f,.49f,.46f,.5f,.45f,.4f,.44f,.37f,.33f)
        ridge(0xFF694DA3,.36f,.38f,.43f,.52f,.5f,.57f,.53f,.58f,.51f,.55f,.58f,.57f,.53f,.48f,.4f)
        ridge(0xFF493987,.41f,.47f,.53f,.59f,.61f,.64f,.61f,.64f,.61f,.60f,.55f,.52f,.46f)
        drawRect(Brush.verticalGradient(listOf(Color(0xFFE999B1),Color(0xFF6F5AAF),Color(0xFF413773)),
            startY=h*.62f),topLeft=Offset(0f,h*.62f))
        repeat(55) {
            val y = random.nextFloat()
            val x = .71f + (random.nextFloat()-.5f)*(.14f + y*.23f)
            drawLine(Color(0x60FFE0C3),Offset(w*x,h*(.62f+y*.29f)),
                Offset(w*(x + random.nextFloat()*.08f),h*(.62f+y*.29f)),h*.003f)
        }
        ridge(0xFF352D6D,.46f,.54f,.62f,.67f,.68f,.74f,.79f,.83f,.80f,.71f,.68f,.61f,.55f)
        val trees = Path()
        repeat(170) {
            val x = random.nextFloat()
            val distance = abs(x - .63f)
            val base = .94f - distance * .66f
            val height = (.025f + random.nextFloat() * .29f) * (distance + .1f)
            repeat(3) { i ->
                val y = (base - height * (1f - i * .26f)) * h
                val spread = height * h * (.1f + .031f * i)
                trees.moveTo(x*w, y)
                trees.lineTo(x*w + spread, y + height*h*.56f)
                trees.lineTo(x*w - spread, y + height*h*.56f)
                trees.close()
            }
        }
        drawPath(trees,Color(0xFF201B4E))
        ridge(0xFF201B4E,.52f,.61f,.68f,.78f,.84f,.92f,.87f,.78f,.69f)
        drawRect(Brush.verticalGradient(listOf(Color.Transparent,Color(0xE612102E)),startY=h*.39f))
    }
}
