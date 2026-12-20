"""Audit concrete worksheet conversions, original parts and visible chart marks."""
from decimal import Decimal
from collections import Counter
from itertools import combinations
from pathlib import Path
import hashlib,re
import fitz

def converted(wb,cell,raw,cache_book):
    # One local reference with a numeric scale only. Never execute workbook text.
    from native import need
    origin=cell.parent.title+'!'+cell.coordinate
    m=re.fullmatch(r"=\s*(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?(\$?[a-zA-Z]{1,3}\$?[1-9]\d{0,6})\s*([*/])\s*(\d+(?:\.\d+)?)\s*",cell.value)
    need(m is not None,'chart formula or sparse point at '+origin+' (unsupported reference)')
    sheet=(m[1] or m[2] or cell.parent.title).replace("''","'")
    address=m[3].replace('$','').upper()
    need(sheet in wb.sheetnames and '[' not in sheet,'external or missing dependency at '+origin)
    dependency=wb[sheet][address]
    loc=sheet+'!'+address
    need(dependency.data_type=='n' and type(dependency.value) in (float,int),'non-constant dependency '+loc+' at '+origin)
    factor=Decimal(m[5]);base=Decimal(str(dependency.value))
    need(base.is_finite() and 0<factor<=Decimal('1e18'),'invalid scale at '+origin)
    result=base*factor if m[4]=='*' else base/factor
    need(result.is_finite() and result==Decimal(raw) and Decimal(str(float(result)))==result,
         f'formula cache conflict {origin} from {loc}: {result} vs {raw}')
    existing=cache_book[cell.parent.title][cell.coordinate].value
    need(existing is None or (type(existing) in (float,int) and Decimal(str(existing))==result),'stale XLSX result '+origin)
    return float(result),dict(cell=origin,formula=cell.value,dependency=loc,input=dependency.value,
        output=str(result),xlsx_cached=existing,chart_cached=raw)

def frame(obj):
    x,y,w,h=[z/12700 for z in (obj.left,obj.top,obj.width,obj.height)]
    return fitz.Rect(x,y,x+w,y+h)

def inventory(deck):
    from native import unpack_chart
    pages=[]
    for i,slide in enumerate(deck.slides,1):
        record=dict(page=i,title=slide.shapes.title.text if slide.shapes.title is not None else '',
            notes=slide.notes_slide.notes_text_frame.text if slide.has_notes_slide and slide.notes_slide.notes_text_frame else '',
            objects=[],conflicts=[])
        for ob in slide.shapes:
            item=dict(id=ob.shape_id)
            if ob.has_chart:
                item['type']='chart'
                try:
                    part=ob.chart.part
                    item.update(workbook_sha256=hashlib.sha256(part.chart_workbook.xlsx_part.blob).hexdigest(),
                        cache=[list(s.values) for s in ob.chart.series])
                    item['bindings']=unpack_chart(part)
                except Exception as exc:
                    record['conflicts'].append(f'p.{i} chart {ob.shape_id}: {exc}')
            elif ob.has_table:
                item['table']=[[c.text for c in row.cells] for row in ob.table.rows]
            elif ob.has_text_frame:item['text']=ob.text
            record['objects'].append(item)
        pages.append(record)
    return pages

from ticks import axis_check,parse_number as num,percent_title

def area(r):return max(0,r.width)*max(0,r.height)

def mid(box):return (box.x0+box.x1)/2

def check_chart(obj,spans,drawings):
    box=frame(obj);chart=obj.chart
    data=list(chart.series)
    result=dict(id=obj.shape_id,frame=list(box),issues=[],points=[])
    warn=result['issues'].append
    plot=chart.plots[0]
    if len(chart.plots)!=1 or not chart._chartSpace.xpath('.//c:barChart/c:barDir[@val="col"]') or not chart._chartSpace.xpath('.//c:barChart/c:grouping[@val="clustered"]'):
        warn('check non-clustered or non-column chart marks manually')
        return result
    cats=[str(c.label) for c in plot.categories]
    pts=[(c,s.name,Decimal(str(s.values[i]))) for i,c in enumerate(cats) for s in data]
    axis=chart.value_axis
    lo,hi=axis.minimum_scale,axis.maximum_scale
    result.update(minimum=lo,maximum=hi,formats=chart._chartSpace.xpath('.//c:dLbls/c:numFmt/@formatCode'))
    reverse=bool(axis.reverse_order)
    result.update(reversed=reverse,clipped=[],tight=[])
    margin=(hi-lo)*.07 if lo is not None and hi is not None and hi>lo and plot.has_data_labels else 0
    for cat,name,v in pts:
        if (lo is not None and v<Decimal(str(lo))) or (hi is not None and v>Decimal(str(hi))):
            result['clipped'].append([cat,name,str(v)])
            warn(f'{cat}/{name} {v} outside axis [{lo}, {hi}]')
        elif margin and min(float(v)-lo,hi-float(v))<margin:
            side='min' if float(v)-lo < hi-float(v) else 'max'
            result['tight'].append(side)
            warn(f'{cat}/{name} label {v} near {side} axis boundary, check clearance')
    local=[(t,r) for t,r in spans if box.contains(r)]
    labels=[(t,r) for t,r in local if t in cats]
    nums=[(t,r) for t,r in local if num(t) is not None and t not in cats]
    xs=sorted(mid(r) for _,r in labels)
    if len(xs)!=len(cats) or len(xs)<2 or len(set(cats))!=len(cats):
        warn('category positions ambiguous, inspect labels')
        return result
    gap=min(b-a for a,b in zip(xs,xs[1:]))
    bars=[r for r in drawings if box.contains(r) and r.width>2 and r.height>1 and
          r.width<gap and xs[0]-gap/2<=mid(r)<=xs[-1]+gap/2]
    freq=Counter(round(y,1) for r in bars for y in (r.y0,r.y1))
    if not freq:
        warn('no measurable bar geometry in PDF')
        return result
    baseline=freq.most_common(1)[0][0]
    bars=sorted([r for r in bars if min(abs(r.y0-baseline),abs(r.y1-baseline))<.25],key=mid)
    result.update(zero_edge=baseline,bars=[list(r) for r in bars])
    for title,rect in labels:
        if any(area((rect & r))>max(1,.02*area(rect)) for r in bars):
            warn(f'category label touches bar: {title}')
    if len(bars)!=len(pts) or any(v==0 for _,_,v in pts):
        warn(f'{len(bars)} distinct visible bars for {len(pts)} points, check crop or zero values')
        return result
    if [t for t,r in sorted(labels,key=lambda p:mid(p[1]))]!=cats:
        warn('category display order differs from chart order')
        return result
    measured=[]
    for i,((cat,name,v),r) in enumerate(zip(pts,bars,strict=True)):
        rec=dict(category=cat,series=name,value=str(v),bar=list(r))
        result['points'].append(rec)
        if abs(mid(r)-xs[i//len(data)])>gap/2:warn(f'{cat}/{name} cannot align bar')
        if ((v<0)!=reverse)!=(r.y1>baseline+.25):warn(f'{cat}/{name} bar direction vs {v}')
        if not plot.has_data_labels:continue
        candidates=[(t,b) for t,b in nums if abs(mid(b)-mid(r))<max(2,r.width*.35)]
        if len(candidates)!=1:
            warn(f'{cat}/{name} ambiguous value label for {v}')
            continue
        t,b=candidates[0];measured.append((t,b))
        rec.update(label=t,box=list(b))
        if re.search('[%％]',t) and not (axis.has_title and percent_title(axis.axis_title.text_frame.text)):
            warn(f'{cat}/{name} percentage point label conflicts with unit')
        if num(t)!=v:warn(f'{cat}/{name} rendered label {t} vs signed value {v}')
    for (s,r),(t,b) in combinations(labels+measured,2):
        if area((r & b))>2:warn(f'overlapping chart labels: {s} / {t}')
    return result

def prove_low_label(record,spans,paint):
    """Recognise positive single-series columns whose printed label is above a small bar.
    Leave unresolved, clipped or otherwise questionable plots for review."""
    if record.get('tight')!=['min'] or record.get('clipped') or record.get('reversed'):return
    details=record.get('value_axis',{})
    if (not details.get('verified') or details.get('issues') or details.get('minimum')!=0 or
        not details.get('points_per_unit') or len(record.get('issues',[]))!=1):return
    rows=record.get('points',[])
    if not rows or len(set(q['series'] for q in rows))!=1 or any('box' not in q for q in rows):return
    hi=float(details['maximum'])
    if any(float(r['value'])<=0 for r in rows):return
    candidates=[r for r in rows if float(r['value'])<hi*.07]
    if len(candidates)!=1:return
    r=candidates[0];expected=f"{r['category']}/{r['series']} label {r['value']} near min axis boundary, check clearance"
    if record['issues']!=[expected]:return
    target=fitz.Rect(r['box']);bar=fitz.Rect(r['bar']);chart=fitz.Rect(record['frame'])
    if not (target.height>0 and target.width>0 and bar.height>0 and bar.width>0):return
    if abs(mid(target)-mid(bar))>1.0 or float(r['value'])!=float(num(r['label'])):return
    if abs(bar.height-details['points_per_unit']*float(r['value']))>.5:return
    if abs(bar.y1-details['baseline'])>.5:return
    pad=max(1.5,.12*target.height)
    gap=bar.y0-target.y1
    wide=target+(-pad,-pad,pad,pad)
    if gap<pad or not chart.contains(wide) or target.y1>=details['baseline']-pad:return
    texts=[(t,list(b)) for t,b in spans if wide.intersects(b)]
    if texts!=[(r['label'],list(target))]:return
    if any(wide.intersects(b) for b in paint):return
    record['resolved_clearance']=dict(notice=expected,printed=target.y1,bar_top=bar.y0,gap_pt=gap,required_pt=pad,
        baseline=details['baseline'],subject=r['category'],value=r['value'],label_box=list(target),bar_box=list(bar))
    record['issues']=[]

def visual(deck,pdf):
    pages=[]
    with fitz.open(pdf) as doc:
        for i,(s,p) in enumerate(zip(deck.slides,doc,strict=True),1):
            spans=[(a['text'].strip(),fitz.Rect(a['bbox'])) for b in p.get_text('dict',flags=0)['blocks'] for line in b.get('lines',[]) for a in line['spans'] if a['text'].strip()]
            draws=[d['rect'] for d in p.get_drawings() if d.get('fill') and min(d['fill'])<.93]
            row=dict(page=i,charts=[],intersections=[],warnings=[])
            for shape in s.shapes:
                if shape.has_chart:
                    try:record=check_chart(shape,spans,draws)
                    except Exception as exc:record=dict(id=shape.shape_id,issues=[f'cannot resolve PDF plot geometry: {exc}'])
                    try:
                        tick=axis_check(shape,spans,record)
                    except Exception as exc:
                        tick=dict(verified=False,issues=[f'cannot verify printed value axis: {exc}'])
                    record['value_axis']=tick
                    record['issues'].extend('value axis: '+v for v in tick['issues'])
                    if record.get("tight") and len(shape.chart.series)==1:
                        prove_low_label(record,spans,draws)
                    row['charts'].append(record)
                    row['warnings'].extend(f"p.{i} chart {shape.shape_id}: {v}" for v in record['issues'])
                if not (shape.has_chart or shape.has_table):continue
                for other in s.shapes:
                    if not other.has_text_frame or not other.text.strip():continue
                    box=frame(shape);caption=frame(other)
                    overlap=box & caption
                    if area(overlap)<=1:continue
                    fragments=[t for t,b in spans if area((b & overlap))>1 and t in other.text]
                    row['intersections'].append(dict(object=shape.shape_id,caption=other.shape_id,overlap=list(overlap),fragments=fragments))
                    row['warnings'].append(f'p.{i} caption/text {other.shape_id} crosses object {shape.shape_id}, check occlusion')
            pages.append(row)
    return pages
