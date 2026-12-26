"""Pre-save checks for new presentations. Never save files or modify a layout here."""
import unicodedata
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.util import Pt


def _text(shape):
    return shape.has_text_frame and bool(shape.text.strip())


def _rect(shape):
    x, y, w, h = shape.left, shape.top, shape.width, shape.height
    if None in (x, y, w, h):
        raise ValueError("Unresolved shape bounds. Inspect the layout before saving.")
    return x, y, x+w, y+h


def _overlap(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _replacement(slide, s, sw, sh):
    # Only an inherited position with a locally specified height and zero width.
    if not s.is_placeholder or s.rotation or s.height is None or s.height <= 0:
        return None
    trans = s._element.find('{*}spPr/{*}xfrm')
    if trans is None or trans.attrib or trans.find('{*}off') is not None:
        return None
    extent = trans.find('{*}ext')
    if extent is None or extent.get('cx') != '0':
        return None
    idx = s.placeholder_format.idx
    choices = [u for u in slide.slide_layout.placeholders if u.placeholder_format.idx == idx]
    if len(choices) != 1:
        return None
    layout = choices[0]
    if layout.rotation or layout.placeholder_format.type not in (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT):
        return None
    left, top, right, bottom = _rect(layout)
    if (s.left, s.top) != (left, top) or right <= left or bottom <= top:
        return None
    end = top + s.height
    if end > bottom:
        return None
    neighbours = []
    for other in slide.shapes:
        if other.shape_id == s.shape_id:
            continue
        if other.rotation or getattr(other, 'shapes', None) is not None:
            return None
        box = _rect(other)
        if box[0] < right and box[2] > left:
            neighbours.append((box, other))
    # A short paragraph frame before a table can lose its last line.
    # Use only clear space between the heading and the next table.
    above = [b[3] for b, other in neighbours if b[3] <= top]
    below = sorted([(b[1], bool(other.has_table)) for b, other in neighbours if b[1] >= end])
    if above and below and below[0][1] and below[0][0]-end <= Pt(16):
        start, stop = max(above)+Pt(2), below[0][0]-Pt(6)
        if start <= top and end <= stop <= bottom:
            top, end = start, stop
    area = (left, top, right, end)
    if not (0 <= left < right <= sw and 0 <= top < end <= sh):
        return None
    if any(_overlap(area, box) for box, _ in neighbours):
        return None
    return left, top, right-left, end-top


def prepare(prs, *, allow_new_layout=False):
    """Handle zero-area text before saving a newly generated deck, only when permitted.

    No write to disk. Existing normal text frames and empty placeholders are untouched.
    Caller is responsible for authorisation, preview and read-back. Fail before changing
    any frame if any affected top-level text cannot be handled.
    """
    updates = []
    for page, slide in enumerate(prs.slides, 1):
        for s in slide.shapes:
            if not _text(s) or ((s.width or 0)>0 and (s.height or 0)>0):
                continue
            proposal = _replacement(slide, s, prs.slide_width, prs.slide_height) if allow_new_layout is True else None
            if proposal is None:
                raise ValueError(f"page {page}, shape {s.shape_id}: inspect zero or unresolved text bounds")
            updates.append((page, s, proposal))
    if len(set(p for p, _, _ in updates)) != len(updates):
        raise ValueError("Multiple unresolved frames on one slide. Lay them out separately.")
    notes = []
    for page, s, bounds in updates:
        before = [s.left, s.top, s.width, s.height]
        s.left, s.top, s.width, s.height = bounds
        notes.append(dict(page=page, shape=s.shape_id, before_emu=before, after_emu=list(bounds)))
    return notes


def check(pptx_path, pdf_path):
    """Report uncertain text coverage separately from provably empty dimensions."""
    from pptx import Presentation
    import fitz

    def clean(x):
        return ''.join(unicodedata.normalize('NFKC', x).replace('\u00ad', '').split()).casefold()

    prs = Presentation(pptx_path)
    warnings = []
    with fitz.open(pdf_path) as pdf:
        if len(prs.slides) != len(pdf):
            raise ValueError("Different page counts in deck and export.")
        for page, (slide, pg) in enumerate(zip(prs.slides, pdf), 1):
            for s in slide.shapes:
                if not _text(s):
                    continue
                if s.width == 0 or s.height == 0:
                    raise ValueError(f"page {page}, shape {s.shape_id}: nonempty text has zero area")
                if s.rotation or None in (s.left, s.top, s.width, s.height):
                    warnings.append((page, s.shape_id, 'manual geometry check'))
                    continue
                rect = fitz.Rect(*(v / 12700 for v in _rect(s)))
                seen = clean(pg.get_text(clip=rect+(-2, -2, 2, 2)))
                for i, p in enumerate(s.text_frame.paragraphs, 1):
                    if clean(p.text) not in seen:
                        warnings.append((page, s.shape_id, f'check paragraph {i} on the rendered page'))
    return warnings


def _empty_unpainted(s):
    """Only skip an explicitly unpainted, empty foreground auto shape."""
    el = s._element
    if not el.tag.endswith('}sp') or s.is_placeholder or _text(s):
        return False
    sp = el.find('{*}spPr')
    if sp is None or sp.find('{*}noFill') is None or sp.find('{*}ln/{*}noFill') is None:
        return False
    return not any(el.find('.//{*}' + t) is not None for t in
                   ('blipFill', 'pattFill', 'effectLst', 'effectDag', 'solidFill', 'gradFill', 'fld'))


def audit_body(prs, *, editable=False):
    """Preflight top-level horizontal body placeholders of a *new* presentation.

    A bounding-box intersection is a request for inspection, not proof of occlusion.
    No geometry writes until the entire deck has passed. Only a single unresolved
    width per slide can be restored, with its original position retained.
    """
    from copy import deepcopy
    todo = []
    sw, sh = prs.slide_width, prs.slide_height
    if not sw or not sh:
        raise ValueError('Inspect slide dimensions before layout.')
    for number, slide in enumerate(prs.slides, 1):
        shapes = list(slide.shapes)
        if any(obj.rotation or getattr(obj, 'shapes', None) is not None for obj in shapes):
            raise ValueError(f'page {number}: check rotations or groups in preview')
        restored = False
        for i, s in enumerate(shapes):
            if not s.is_placeholder or s.placeholder_format.type not in (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT) or not _text(s):
                continue
            label = f'page {number}, body {s.shape_id}'
            area = _rect(s)
            if s.width <= 0 or s.height <= 0:
                proposal = _replacement(slide, s, sw, sh) if editable is True else None
                if restored or proposal is None or proposal[:2] != (s.left, s.top):
                    raise ValueError(label + ': inspect collapsed body and permission')
                left, top, width, height = proposal
                area = left, top, left+width, top+height
                todo.append((number, s, proposal))
                restored = True
            if not (0 <= area[0] < area[2] <= sw and 0 <= area[1] < area[3] <= sh):
                raise ValueError(label + ': body outside slide')
            for j, other in enumerate(shapes):
                if i == j or _empty_unpainted(other):
                    continue
                if not _overlap(area, _rect(other)):
                    continue
                if j < i and not (_text(other) or other.has_table or other.has_chart or other.is_placeholder):
                    continue
                raise ValueError(label + f': check overlap with shape {other.shape_id}, back to front')
    backups = [(s._element, deepcopy(s._element.find('{*}spPr'))) for _, s, _ in todo]
    applied = []
    try:
        for number, s, proposal in todo:
            before = [s.left, s.top, s.width, s.height]
            s.width, s.height = proposal[2:]
            after = [s.left, s.top, s.width, s.height]
            if tuple(after) != proposal:
                raise ValueError(f'page {number}: bounds changed during width recovery')
            applied.append(dict(page=number, shape=s.shape_id, before_emu=before, after_emu=after))
    except Exception:
        for el, old in backups:
            el.replace(el.find('{*}spPr'), old)
        raise
    return applied
