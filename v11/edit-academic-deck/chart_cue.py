"""Confirm optional pointing directions on an exported single-series column chart."""
import fitz

class CueMismatch(Exception):
    pass

def check(ok,msg):
    if not ok:
        raise CueMismatch(msg)

def inspect(page,sl,section,cue):
    charts=[x for x in sl.shapes if x.has_chart]
    check(len(charts)==1,'verify chart count')
    c=charts[0]
    crop=fitz.Rect(*(x/12700 for x in (c.left,c.top,c.left+c.width,c.top+c.height)))
    points=section['points']
    bars=sorted([z['rect'] for z in page.get_drawings()
                 if z.get('fill') and z['rect'] in crop and z['rect'].width>3 and z['rect'].height>3],
                key=lambda r:r.x0)
    check(len(bars)==len(points),'rendered bar count')
    spans=[(fitz.Rect(t['bbox']),t['text'].strip()) for b in page.get_text('dict',clip=crop,flags=0)['blocks']
           for line in b.get('lines',[]) for t in line['spans'] if t['text'].strip()]
    rows=[]
    for i,(bar,pt) in enumerate(zip(bars,points)):
        mid=(bar.x0+bar.x1)/2
        check(abs(bar.y1-bars[0].y1)<1 and (not i or bars[i-1].x1<bar.x0),'overlap or baseline')
        def centered(rect):return abs((rect.x0+rect.x1)/2-mid)<max(2,bar.width*.14)
        names=[r for r,v in spans if v==pt['group'] and centered(r) and r.y0>=bar.y1-1]
        values=[r for r,v in spans if v==pt['mean'] and centered(r) and r.y1<=bar.y0+1]
        check(len(names)==len(values)==1,'missing, ambiguous or displaced label')
        rows.append(dict(position=i+1,group=pt['group'],value=pt['mean'],bar=list(bar),
                         label=list(names[0]),value_box=list(values[0])))
    indices=cue['from_left']
    check(len(indices)==2 and len(set(indices))==2 and all(type(q)==int and 0<q<=len(rows)for q in indices),'invalid cue')
    check([rows[j-1]['group']for j in indices]==cue['groups'],'wrong order')
    return rows
