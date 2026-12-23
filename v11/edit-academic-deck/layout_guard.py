"""Check the actual first export of newly generated pages before moving labels or citations."""
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json, shutil, fitz
from pptx import Presentation
from opc import Package, one, xp, need
from citations import obstacles
import deck

def rect(shape):
    x,y,w,h=[v/12700 for v in (shape.left,shape.top,shape.width,shape.height)]
    return fitz.Rect(x,y,x+w,y+h)

def flat(text):
    return ''.join(text.split())

def number(text):
    try:
        v=Decimal(text.replace('−','-'))
        return v if v.is_finite() else None
    except InvalidOperation:
        return None

def footer(page, slide, spans, expected):
    source=one(s for s in slide.shapes if s.has_text_frame and s.text==expected)
    frame=rect(source)
    need(frame.y0>=page.rect.height*.8,'citation outside the footer band')
    item=one(sp for sp in spans if flat(sp['text'])==flat(expected) and
             frame.intersects(fitz.Rect(sp['bbox'])))
    ink=fitz.Rect(item['bbox'])
    need((frame+(-1,-1,1,1)).contains(ink) and page.rect.contains(ink),'clipped citation')
    occupied=[fitz.Rect(v['bbox']) for v in spans if v is not item]
    near=[list(b) for b in occupied if (ink+(-4,-2,4,2)).intersects(b)]
    result=dict(source=expected,shape=source.shape_id,frame=list(frame),ink=list(ink),
                font=item['size'],occupied=near)
    if not near:return result
    # Keep the same text, font, vertical position and page. Reserve other layout objects.
    width=max(94,1.15*ink.width+22)
    gaps=[(32,page.rect.width-32)]
    boxes=list(occupied)+[box for box in obstacles(slide) if box!=frame]
    for box in boxes:
        if box.y1+3<=frame.y0 or box.y0>=frame.y1+3:continue
        free=[]
        for left,right in gaps:
            if box.x0-9>=left+width:free.append((left,min(right,box.x0-9)))
            if box.x1+9<=right-width:free.append((max(left,box.x1+9),right))
        gaps=free
    options=[max(a,min(frame.x0,b-width)) for a,b in gaps if b-a>=width]
    if options:
        result['shift']=[min(options,key=lambda x:abs(x-frame.x0)),width]
    return result

def chart_geometry(obj,spans):
    chart=obj.chart
    if len(chart.series)!=1 or not any(v is not None and v<0 for v in chart.series[0].values):
        return None
    series=chart.series[0]
    keys=[c.label for c in chart.plots[0].categories]
    bounds=rect(obj)
    labels=[(s['text'].strip(),fitz.Rect(s['bbox'])) for s in spans if bounds.contains(fitz.Rect(s['bbox']))]
    midpoint=lambda b:(b.x0+b.x1)/2
    categories=[one(b for t,b in labels if t==key) for key in keys]
    numeric=[(number(t),b) for t,b in labels if number(t)!=None]
    ticks=sorted((b.y0,str(v)) for v,b in numeric if b.x1<min(midpoint(c) for c in categories)-6)
    need(len(ticks)>=2,'cannot verify signed scale')
    values=[]
    for key,c,v in zip(keys,categories,series.values,strict=True):
        label=one(b for n,b in numeric if n==Decimal(str(v)) and abs(midpoint(c)-midpoint(b))<3)
        values.append(dict(name=key,value=str(v),category=list(c),number=list(label)))
    return dict(part=str(chart.part.partname).lstrip('/'),box=list(bounds),points=values,
                ticks=[t[1] for t in ticks],labels=labels)

def signed(page,slide,spans):
    reports=[]
    for obj in slide.shapes:
        if not obj.has_chart:continue
        record=chart_geometry(obj,spans)
        if not record:continue
        marks=record.pop('labels');bounds=fitz.Rect(record['box'])
        rects=[d['rect'] for d in page.get_drawings() if d.get('fill') and bounds.contains(d['rect'])
               and 11<d['rect'].width<bounds.width*.45 and d['rect'].height>.15]
        bars=[]
        for pt in record['points']:
            if not Decimal(pt['value']):continue
            c=pt['category']
            bar=one(b for b in rects if abs(b.x0+b.x1-c[0]-c[2])<6)
            bars.append(bar)
        problems=[]
        for pt in record['points']:
            for kind in ('category','number'):
                ink=fitz.Rect(pt[kind])
                collisions=[t for t,b in marks if b!=ink and b.intersects(ink)]
                if collisions or any(ink.intersects(b) for b in bars):
                    problems.append(dict(name=pt['name'],element=kind,other=collisions))
        record.update(bars=[list(b) for b in bars],collisions=problems)
        reports.append(record)
    return reports

def measure(source,pdf,anchors):
    p=Presentation(source)
    rows=[]
    with fitz.open(pdf) as doc:
        for i,(slide,page,anchor) in enumerate(zip(p.slides,doc,anchors,strict=True),1):
            cite='   /   '.join(dict.fromkeys(f"{q['file']} p. {q['page']}" for q in anchor['quotes']))
            spans=[v for b in page.get_text('dict',flags=0)['blocks'] for l in b.get('lines',[]) for v in l['spans'] if flat(v['text'])]
            rows.append(dict(page=i,part=str(slide.part.partname).lstrip('/'),
                             footer=footer(page,slide,spans,cite),charts=signed(page,slide,spans)))
    return rows

def adjust(package,before,side):
    # Only the generated citation x/cx and native category tick position may change.
    edited=set()
    for page in before:
        f=page['footer']
        if f['occupied']:
            need('shift' in f,'no horizontal clearance for the complete source in its footer')
            key=page['part']
            shape=one(xp(package.xml(key),f".//p:sp[p:nvSpPr/p:cNvPr[@id='{f['shape']}']]"))
            base='./p:spPr/a:xfrm/'
            x,width=f['shift']
            one(xp(shape,base+'a:off')).set('x',str(round(x*12700)))
            one(xp(shape,base+'a:ext')).set('cx',str(round(width*12700)))
            edited.add(key)
        for obj in page['charts']:
            if not obj['collisions']:continue
            key=obj['part'];axis=one(xp(package.xml(key),'.//c:catAx/c:tickLblPos'))
            need(axis.get('val')=='nextTo','unexpected explicit category position')
            axis.set('val',side);edited.add(key)
    return edited

def acceptable(before,after):
    for old,new in zip(before,after,strict=True):
        a,b=old['footer'],new['footer']
        if b['occupied'] or any(a[k]!=b[k] for k in ('source','font','shape')):return False
        if a['frame'][1::2]!=b['frame'][1::2]:return False
        for p,q in zip(old['charts'],new['charts'],strict=True):
            if p['ticks']!=q['ticks'] or q['collisions']:return False
            values=lambda z:[(t['name'],t['value']) for t in z['points']]
            if values(p)!=values(q):return False
    return True

def review(tmp,proof,anchors):
    report=deck.review(tmp,proof)
    metadata=dict(trials=[])
    root=tmp.parent
    def save():
        (root/'layout-review.json').write_text(json.dumps(metadata,indent=2,ensure_ascii=False))
    try:
        before=measure(tmp,proof/'presentation.pdf',anchors)
        metadata['first']=before
        if acceptable(before,before):
            metadata['outcome']='unchanged'
            return report
        original=tmp.read_bytes()
        (root/'before-layout.pptx').write_bytes(original)
        needs_axis=any(c['collisions'] for r in before for c in r['charts'])
        for side in (['low','high'] if needs_axis else ['low']):
            package=Package(original)
            edited=adjust(package,before,side)
            trial=dict(label_side=side if needs_axis else None,parts=sorted(edited))
            metadata['trials'].append(trial)
            folder=root/('trial-'+side);folder.mkdir()
            candidate=folder/'presentation.pptx'
            candidate.write_bytes(package.dump(edited))
            audit=deck.review(candidate,folder/'proof')
            after=measure(candidate,folder/'proof/presentation.pdf',anchors)
            trial['measured']=after
            if not acceptable(before,after):continue
            # Reject spillover into untouched slides, even on a fresh export.
            changed={r['page'] for r in before if r['footer']['occupied'] or any(c['collisions'] for c in r['charts'])}
            need(all(i in changed or a['raster_sha256']==b['raster_sha256'] for i,(a,b) in
                     enumerate(zip(report['slides'],audit['slides'],strict=True),1)),'unrelated render changed')
            proof.rename(root/'before-layout-proof')
            shutil.copytree(folder/'proof',proof)
            shutil.copyfile(candidate,tmp)
            metadata['outcome']='verified'
            return audit
        raise ValueError('no verified native label placement preserving the scale')
    except Exception as exc:
        metadata.update(outcome='blocked',reason=str(exc))
        raise
    finally:
        save()
