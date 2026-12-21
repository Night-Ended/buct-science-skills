"""Read the value axis separately from data labels. Never modify the drawing."""
from decimal import Decimal
from statistics import median
from math import isfinite
import re
import fitz

def percent_title(title):
    return bool(re.search(r'(?:[(（\[]\s*(?:%|％|percent|percentage)\s*[)）\]]|(?:^|\s)(?:%|％|percent|percentage)$|百分比|百分率)',title.strip(),re.I))

def parse_number(s):
    t=s.strip().replace('−','-').replace('％','%')
    if t.startswith('(') and t.endswith(')'):t='-'+t[1:-1]
    pct=t.endswith('%')
    if pct:t=t[:-1].strip()
    if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?',t):return None
    v=Decimal(t)
    return v/100 if pct else v

def axis_check(obj,spans,mark):
    c=obj.chart
    axis=c.value_axis
    title=axis.axis_title.text_frame.text if axis.has_title else ''
    nodes=c._chartSpace.xpath('.//c:valAx')
    result=dict(title=title,ticks=[],issues=[],verified=False)
    warn=result['issues'].append
    if len(nodes)!=1 or nodes[0].xpath('./c:scaling/c:logBase|./c:dispUnits'):
        warn('cannot verify multiple, logarithmic or display-unit axes')
        return result
    ax=nodes[0]
    formats=ax.xpath('./c:numFmt/@formatCode')
    result.update(formats=formats,linked=ax.xpath('./c:numFmt/@sourceLinked'),
                  minimum=axis.minimum_scale,maximum=axis.maximum_scale,step=axis.major_unit,
                  reversed=bool(axis.reverse_order),percent_title=percent_title(title))
    if ax.xpath('./c:delete[@val="1" or @val="true"]|./c:tickLblPos[@val="none"]'):
        warn('hidden axis or tick labels, no visual scale verified')
        return result
    if not mark.get('bars') or 'zero_edge' not in mark:
        warn('cannot locate value axis relative to bars')
        return result
    bars=mark['bars']
    x,y,w,h=[v/12700 for v in (obj.left,obj.top,obj.width,obj.height)]
    rect=fitz.Rect(x,y,x+w,y+h)
    left=min(b[0] for b in bars);right=max(b[2] for b in bars)
    sides=[[],[]]
    for t,b in spans:
        if not rect.contains(b):continue
        line=t.strip()
        if not re.search(r'\d',line):continue
        if line==title:continue
        if b.x1<left:side=0
        elif b.x0>right:side=1
        else:continue
        v=parse_number(line)
        sides[side].append(dict(text=line,box=list(b),cy=(b.y0+b.y1)/2,
                               value=str(v) if v is not None else None,percent=bool(re.search('[%％]',line))))
    if sum(bool(v) for v in sides)!=1:
        warn('ambiguous or absent tick column')
        return result
    ticks=sorted(sides[0] or sides[1],key=lambda item:item['cy'],reverse=not axis.reverse_order)
    result['ticks']=ticks
    if len(ticks)<2 or any(item['value'] is None for item in ticks):
        warn('insufficient or unreadable tick labels, inspect printed scale')
        return result
    pct=result['percent_title']
    if any(t['percent']!=pct for t in ticks if Decimal(t['value'])!=0):
        warn(f'printed percent unit conflicts with axis title {title!r}')
    if any('%' in v or '％' in v for v in formats) and not pct:
        warn(f'percent format {formats} lacks explicit matching unit in {title!r}')
    values=[Decimal(t['value']) for t in ticks]
    if any(a>=b for a,b in zip(values,values[1:])):
        warn('ticks do not increase in native axis direction; inspect negative signs or rounding')
    lo,hi,step=(Decimal(str(v)) if v is not None else None for v in (axis.minimum_scale,axis.maximum_scale,axis.major_unit))
    expected=None
    if None not in (lo,hi,step):
        if step<=0 or hi<=lo or (hi-lo)/step>2048:
            warn('invalid or excessively dense fixed scale')
            return result
        expected=[lo+step*i for i in range(int((hi-lo)/step)+1)]
        result['expected']=[str(v) for v in expected]
        if len(ticks)!=len(expected):warn(f'printed tick count {len(ticks)} vs {len(expected)} fixed marks')
        for item,v,reference in zip(ticks,values,expected):
            item['expected']=str(reference)
            if v!=reference:warn(f"tick {item['text']} normalizes to {v}, expected {reference} (check sign and scale)")
    # Derive pixels per native unit independently of printed values. Exclude clipped bars.
    pts=mark.get('points',[])
    scales=[]
    for p in pts:
        v=float(p['value'])
        if v==0 or (lo is not None and Decimal(p['value'])<lo) or (hi is not None and Decimal(p['value'])>hi):continue
        b=p['bar']
        if b[3]-b[1]>3:scales.append((b[3]-b[1])/abs(v))
    if len(scales)<2 or not all(isfinite(z) and z>0 for z in scales):
        warn('too few measurable unclipped bars for scale verification')
        return result
    scale=median(scales)
    if any(abs(z/scale-1)>.035 for z in scales):warn('inconsistent bar scales or nonzero baseline')
    result.update(points_per_unit=scale,baseline=mark['zero_edge'])
    for t,v in zip(ticks,values):
        pos=mark['zero_edge']+(1 if axis.reverse_order else -1)*float(v)*scale
        error=abs(t['cy']-pos)
        t['residual_pt']=round(error,3) if isfinite(error) else None
        if not isfinite(error) or error>max(2.8,(t['box'][3]-t['box'][1])*.27):
            warn(f"printed tick {t['text']} disagrees with bar positions and numeric magnitude")
    if expected is None:
        gaps=[v-u for u,v in zip(values,values[1:])]
        if len(ticks)<3 or len(set(gaps))!=1 or (step is not None and gaps[0]!=step):
            warn('cannot verify automatic tick interval')
        if lo is not None and values[0]!=lo:warn('unverified lower tick boundary')
        if hi is not None and values[-1]>hi:warn('tick beyond upper boundary')
    result['verified']=not result['issues']
    return result
