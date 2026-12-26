"""Temporary TrueType subset for PDF backends that mislabel CFF collections."""
import tempfile
from pathlib import Path
from matplotlib import font_manager, text
from fontTools.ttLib import TTFont
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen


def subset(src, chars, file):
    # Use only the styles and glyphs actually displayed. Keep the source notices.
    with TTFont(src, fontNumber=0) as face:
        if "CFF " not in face:
            raise ValueError("check Chinese font before PDF export")
        cmap = face.getBestCmap()
        if not chars <= cmap.keys():
            raise ValueError("missing characters in Chinese labels; choose another font")
        mapping = {n: cmap[n] for n in sorted(chars)}
        order = [".notdef"] + sorted(set(mapping.values()) - {".notdef"})
        scripts = face.getGlyphSet()
        upm = face["head"].unitsPerEm
        fb = FontBuilder(upm, isTTF=True)
        fb.setupGlyphOrder(order)
        fb.setupCharacterMap(mapping)
        glyphs = {}
        for name in order:
            pen = TTGlyphPen(None)
            scripts[name].draw(Cu2QuPen(pen, max_err=upm/2000, reverse_direction=True))
            glyphs[name] = pen.glyph()
        fb.setupGlyf(glyphs)
        fb.setupHorizontalMetrics({n: face["hmtx"][n] for n in order})
        h = face["hhea"]
        fb.setupHorizontalHeader(ascent=h.ascent, descent=h.descent, lineGap=h.lineGap)
        names = dict(familyName="FigureSubset", styleName="Regular",
                     fullName="FigureSubset Regular", psName="FigureSubset-Regular")
        for tag in (0, 13, 14):
            notice = face["name"].getDebugName(tag)
            if notice:
                names[tag] = notice
        fb.setupNameTable(names)
        fb.setupOS2(sTypoAscender=h.ascent, sTypoDescender=h.descent,
                    usWinAscent=h.ascent, usWinDescent=-h.descent)
        fb.setupPost()
        fb.save(file)


def save_pdf(fig, out, fonts):
    labels = [o for o in fig.findobj(text.Text) if any(ord(c) >= 0x3000 for c in o.get_text())]
    if not labels:
        fig.savefig(out, dpi=300)
        return
    if len(fonts) < 2:
        raise ValueError("Noto CJK required")
    src = font_manager.findfont(fonts[1], fallback_to_default=False)
    chars = {ord(c) for o in labels for c in o.get_text() if c != "\n"}
    # Matplotlib also measures "lp" to determine line height.
    chars.update(map(ord, "lp "))
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder)/"FigureSubset.ttf"
        subset(src, chars, file)
        original = [o.get_fontproperties().copy() for o in labels]
        try:
            for o in labels:
                o.set_fontproperties(font_manager.FontProperties(fname=str(file), size=o.get_fontsize()))
            fig.savefig(out, dpi=300)
        finally:
            for o, prop in zip(labels, original):
                o.set_fontproperties(prop)
