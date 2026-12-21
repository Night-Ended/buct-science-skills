"""Cross-reference caption, speaker note and cited PDF independently of values."""
import re
from evidence import norm

FIGURE=re.compile(r'(?<![A-Za-z])(?:figure|fig\.?|图)\s*(\d+(?:[.-]\d+)*[a-z]?)(?![a-zA-Z0-9_–-])',re.I)


def unit(name):
    m=re.search(r'[(（\[]([^()（）\[\]]+)[)）\]]\s*$',name)
    return norm(m[1]) if m else ''


def review(caption,notes,source):
    hits=[b for line,b in source if line==caption]
    problems=[]
    conflict=False
    if len(hits)!=1:
        problems.append('no unique matching chart title on cited page')
    figure=FIGURE.match(caption)
    pointers={m[1] for m in FIGURE.finditer(notes)}
    figures=[(line,b,FIGURE.match(line)[1]) for line,b in source if FIGURE.match(line)]
    if figure:
        reported=figure[1]
        if len(pointers)==1 and reported not in pointers:
            conflict=True
            problems.append(f'chart Figure {reported} differs from notes Figure {next(iter(pointers))}')
        elif len(pointers)>1:
            problems.append('multiple figure references in notes. Verify the caption manually.')
        if len(figures)==1 and figures[0][2]!=reported:
            conflict=True
            problems.append(f'chart Figure {reported} differs from source caption {figures[0][0]}')
    return dict(caption_conflict=conflict,caption=caption,caption_boxes=hits,note_figures=sorted(pointers),
                paper_figures=[dict(title=line,bbox=b) for line,b,_ in figures]),problems


def incompatible(axis,caption,header):
    return bool((axis and axis!=header) or (unit(caption) and unit(axis or header)
                and unit(caption)!=unit(axis or header)))


def axis_review(axis,caption,header):
    if axis:
        if axis!=header:return 'axis/header '+axis+' vs '+header+'. Verify units before use.'
        if unit(caption) and unit(axis) and unit(caption)!=unit(axis):
            return 'chart title / axis units differ: '+caption+' vs '+axis
        return ''
    if unit(header) and unit(caption) and unit(header)!=unit(caption):
        return 'chart title / paper header units differ: '+caption+' vs '+header
    return 'no value-axis title. Verify quantity and units independently of matching data.'
