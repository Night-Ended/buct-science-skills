"""Find a free strip for a new source line. All inputs and output are EMUs."""
from numbers import Integral


def place(slide, page_size, band, height, gap=0):
    """Return x, y, width, height inside the approved x, y, w, h band.

    Call after placing all other shapes and before adding this line. Does
    not modify the page or measure text. Include master artwork in margins.
    """
    pw, ph = page_size
    x, y, width, depth = band
    values = (pw, ph, x, y, width, depth, height, gap)
    if (any(isinstance(v, bool) or not isinstance(v, Integral) for v in values)
            or min(pw, ph, width, depth, height) <= 0 or min(x, y, gap) < 0
            or x + width > pw or y + depth > ph):
        raise ValueError("invalid source strip or page")
    top = y
    spans = []
    for shape in slide.shapes:
        if shape.rotation:
            raise ValueError("inspect rotated shapes before adding credits")
        a, b, w, h = shape.left, shape.top, shape.width, shape.height
        if None in (a, b, w, h) or min(w, h) < 0:
            raise ValueError("inspect unresolved geometry")
        if a < x + width + gap and a + w + gap > x:
            spans.append((b - gap, b + h + gap))
    for start, stop in sorted(spans):
        if top + height <= start:
            break
        top = max(top, stop)
    if top + height > y + depth:
        raise ValueError("no free source line inside the permitted strip")
    return x, top, width, height
