package app.luminux.android

// RFC 6143 Cursor rectangles carry a hotspot, BGRX pixels, and one
// MSB-first transparency bit per pixel with each row padded to a byte.
internal class GuestCursor(val width:Int,val height:Int,val hotX:Int,val hotY:Int,
                           color:ByteArray,mask:ByteArray) {
    val pixels=IntArray(width*height) { i ->
        val x=i%width
        val row=i/width
        val visible=mask[row*((width+7)/8)+x/8].toInt() and (128 shr (x%8))
        if(visible==0) 0 else 0xff000000.toInt() or
            ((color[4*i+2].toInt() and 255) shl 16) or
            ((color[4*i+1].toInt() and 255) shl 8) or (color[4*i].toInt() and 255)
    }
    val text=looksLikeText()
    // X11 does not expose widget roles through RFB. Look for a central
    // hotspot, narrow vertical stem and wider caps at both ends.
    private fun looksLikeText():Boolean {
        val spans=IntArray(height)
        var top=height
        var bottom=-1
        for(y in 0 until height) {
            var left=width
            var right=-1
            for(x in 0 until width) if(pixels[y*width+x]!=0) {
                left=minOf(left,x)
                right=x
            }
            if(right>=left) {
                top=minOf(y,top)
                bottom=y
                spans[y]=right-left+1
            }
        }
        val rows=bottom-top+1
        if(rows<7 || hotY !in top+rows/4..bottom-rows/4) return false
        val middle=top+rows/2
        if(pixels[middle*width+hotX]==0) return false
        val band=rows/3
        val stem=(top+band..bottom-band).maxOf { spans[it] }
        if(stem !in 1..rows/2) return false
        return (top until top+band).maxOf { spans[it] }>stem &&
            (bottom-band+1..bottom).maxOf { spans[it] }>stem
    }
}
