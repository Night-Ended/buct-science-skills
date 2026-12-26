"""Read a paired field study from evidence, without a slide-by-slide answer file."""
import re
from decimal import Decimal as D
import fitz
from pathlib import Path

def require(test,msg):
    if not test:raise ValueError(msg)
def one(seq,msg):
    arr=list(seq)
    require(len(arr)==1,msg)
    return arr[0]
def norm(s):return ' '.join(s.replace('−','-').split())
def select(pdf,blocks,order):
    n=order['count'];times=order['durations']
    require(n in (3,4) and len(times)==n and all(type(v) is int and v>0 for v in times) and sum(times)<=order['seconds'],'time or unsupported outline')
    text={k:v['text'].strip() for k,v in blocks.items()}
    keys=list(text)
    def value(k):return norm(text[k])
    def page(k):return blocks[k]['page']
    def get(regex):
        return one((k for k in keys if re.match(regex,value(k),re.I)),'locate '+regex+' or use reviewed plan')
    def between(a,b):
        selected=keys[keys.index(a)+1:keys.index(b)]
        require(selected,'empty section');return selected
    with fitz.open(pdf) as doc:
        require(set(range(1,len(doc)+1))==set(map(page,keys)),'scan requires visual inspection')
    question=get(r'^(?:research question|objective|question|研究问题|目的)$')
    methods=get(r'^(?:methods?|study design|方法)$')
    results=get(r'^(?:results|findings|结果)$')
    interpret=get(r'^(?:interpretation|discussion|解释|讨论)$')
    limits=get(r'^(?:limitations|scope|局限性?|研究局限)$')
    head=get(r'^(?:table|表)\s*\d+[.:：]')
    label=re.match(r'^(?:Table|表)\s*\d+',value(head),re.I)[0]
    continued=one((k for k in keys if re.match(re.escape(label)+r'\s*\(?(?:continued|续)',value(k),re.I)),'missing continued heading')
    require(page(continued)==page(head)+1,'continued table is not adjacent')
    caption=get(r'^(?:fig(?:ure)?\.?|图)\s*\d+[. ：:]')
    figlabel=re.match(r'^(?:fig(?:ure)?\.?|图)\s*\d+',value(caption),re.I)[0]
    q=one(between(question,methods),'inspect research question')
    setup=between(methods,results);findings=between(results,head);qualifier=between(interpret,limits)
    boundary=[k for k in between(limits,caption) if page(k)==page(limits)]
    require(2<=len(setup)<=4 and 2<=len(findings)<=4 and 1<=len(qualifier)<=2 and 1<=len(boundary)<=3,'inspect section lengths')
    headers=[keys[keys.index(k)+1] for k in (head,continued)]
    columns=re.split(r'\s{2,}',text[headers[0]])
    percent=r'[+\-]?(?:\d+(?:[.,]\d+)?|\.\d+)\s*[%％]'
    require(value(headers[0])==value(headers[1]) and len(columns)==4 and
            re.fullmatch(r'(?i)95\s*[%％]\s*(?:CI|confidence intervals?|置信区间)',columns[3]),'continued headings or confidence level')
    stated=re.findall(percent,value(caption))
    require(not stated or all(re.fullmatch(r'95\s*[%％]',v) for v in stated),'figure confidence level vs table')
    m=re.search(r'[(（]([^()（）]+)[)）]',columns[2])
    require(m,'table unit')
    unit=m[1].strip()
    require(unit and columns[2].rstrip().endswith(('('+unit+')','（'+unit+'）')),'check unit heading')
    unit_end=r'(?=\s*(?:$|[.,;:。；，、)）](?!\w)))'
    measured=r'(?<![A-Za-z0-9_./])'+re.escape(unit)+unit_end
    direction=one((k for k in setup if (' minus ' in value(k).casefold() or '减' in value(k)) and re.search(measured,value(k))),'verify contrast order and units')
    number=r'[+-]?\d+(?:\.\d+)?'
    pattern=re.compile(r'(.+?)\s+(\d+)\s+('+number+r')\s+\[('+number+r'),\s*('+number+r')\]')
    rows=[]
    for h in headers:
        for k in keys[keys.index(h)+1:]:
            if page(k)!=page(h) or re.match(r'(?:Supplementary|Table|Fig|表|图|附)',value(k),re.I):break
            match=pattern.fullmatch(value(k))
            if not match:break
            group,size,estimate,low,high=match.groups()
            require(D(low)<=D(estimate)<=D(high) and int(size)>0,'interval bounds or size')
            rows.append(dict(key=k,group=group,n=size,estimate=estimate,low=low,high=high))
    require(len(rows)>=3 and len(set(row['group'] for row in rows))==len(rows) and page(rows[-1]['key'])==page(continued),'check printed table rows')
    primary=rows[0];strata=rows[1:]
    require(re.match(r'^(?:All\b|Overall\b|Total\b|总体|全部)',primary['group'],re.I),'identify primary population')
    require(sum(int(row['n']) for row in strata)==int(primary['n']) and any(re.search(r'(?<!\d)'+primary['n']+r'(?!\d)',text[k]) for k in setup),'sample size or pairing')
    require(len(rows)<=5,'too many groups')
    # Identical units and mutually exclusive, exhaustive unweighted strata only.
    def resolution(row):
        return D(1).scaleb(D(row['estimate']).as_tuple().exponent)
    population=D(primary['n'])
    mean=sum(D(r['n'])*D(r['estimate']) for r in strata)/population
    slack=(resolution(primary)+sum(D(r['n'])*resolution(r) for r in strata)/population)/2
    require(abs(mean-D(primary['estimate']))<=slack,'check weighting, denominators and rounded group means')
    evidence=' '.join(value(k) for k in findings)
    for j,row in enumerate(rows):
        expected=r'(?<![A-Za-z0-9_])'+re.escape(row['group'])+r'\s+(?i:averaged|mean|difference|平均|差值)\s*('+number+r')\s*'+re.escape(unit)+unit_end
        hits=re.findall(expected,evidence)
        require(len(hits)==1 and D(hits[0])==D(row['estimate']),'primary statement' if not j else 'stratum statement mismatch')
    require(primary['group'] in value(findings[0]),'identify main statement')
    uncertain=[row for row in rows if D(row['low'])<=0<=D(row['high'])]
    require(uncertain and all(any(row['group'] in text[k] and re.search(r'includes zero|crosses zero|跨零|包含零',text[k],re.I) for k in qualifier) for row in uncertain),'verify uncertainty language')
    fig=page(caption);figure=[k for k in keys if page(k)==fig]
    with fitz.open(pdf) as doc:
        pg=doc[fig-1];shapes=pg.get_drawings()
        require(len(shapes)>0,'figure geometry or source image requires review')
        rects=[obj['rect'] for obj in shapes]+[fitz.Rect(blocks[k]['bbox']) for k in figure]
        clip=fitz.Rect(min(v.x0 for v in rects)-4,min(v.y0 for v in rects)-4,max(v.x1 for v in rects)+4,max(v.y1 for v in rects)+4)
        require(pg.rect.contains(clip) and clip.width*clip.height<.95*pg.rect.width*pg.rect.height,'check full figure area')
    require(all(sum(value(k)==r['group']+' '+r['estimate'] for k in figure)==1 for r in rows),'figure labels vs estimates')
    axis=one((k for k in figure if '('+unit+')' in value(k)),'figure unit')
    contrast,separator,suffix=value(axis).partition(' (')
    require(contrast and separator and suffix==unit+')' and contrast.casefold() in value(direction).casefold(),'swapped difference')
    geometry=plot_geometry(rows,shapes,figure,blocks,value)
    def cite(k):return dict(block=k,quote=text[k],page=page(k))
    table_keys=[x['key'] for x in rows]
    def slide(role,title,body,oral,extra):
        proof=list(dict.fromkeys([title]+body+oral+extra))
        claims=[]
        for k in proof:
            entry=dict(block=k,quote=text[k],claim=text[k])
            if k in table_keys:
                entry.update(exhibit=dict(label=label,headings=[head]+([continued] if page(k)==page(continued) else [])))
            claims.append(entry)
        return dict(role=role,title=text[title],body=[text[k] for k in body],notes=' '.join(text[k] for k in oral),
                    note_sources=[dict(span=text[k],refs=[cite(k)]) for k in oral],claims=claims)
    slides=[slide('question',q,setup,[q,*setup[:2]],[]),
            slide('results',findings[0],findings[1:],findings,[head,continued,*headers,*table_keys,direction])]
    tail=boundary if n==3 else []
    slides.append(slide('figure',qualifier[0],findings[1:]+tail,qualifier+tail,[caption,*figure]))
    if n==4:slides.append(slide('limits',boundary[0],boundary[1:]+qualifier,boundary,[]))
    # Refer to the plotted quantities. Cues do not introduce new measurements.
    def cue(slide,words,source_keys,reason):
        items=list(dict.fromkeys(source_keys))
        slide['note_sources'].insert(0,dict(span=words,refs=[cite(k) for k in items],reason=reason))
        slide['notes']=words+' '+slide['notes']
    english=bool(re.search(r'[A-Za-z]',value(q))) and not re.search(r'[一-鿿]',value(q))
    if english or re.search(r'[一-鿿]',value(q)):
        for s in slides:
            if s['role']=='results':
                cue(s,'Read the overall estimate first, then compare the groups.' if english else '先看总体估计，再比较各组。',
                    [head,continued,*table_keys],'The first row is the whole sample. The remaining groups partition its count.')
            elif s['role']=='figure':
                cue(s,'Trace each interval against the zero line.' if english else '逐行对照零线，观察区间的位置。',
                    [caption,*[k for k in figure if value(k)=='0'],*[r['key'] for r in uncertain]],'Zero and interval positions checked against the printed table.')
    for i,s in enumerate(slides):
        s.update(page=i+1,seconds=times[i])
    return dict(slides=slides,count=n,seconds=order['seconds'],words_per_minute=order.get('words_per_minute',150),require_note_sources=True,
                geometry=geometry,table_pages=[page(head),page(continued)],columns=columns,rows=rows,contrast=text[direction],label=label,unit=unit,caption=caption,figure_label=figlabel,clip=list(clip),figure_page=fig)


def plot_geometry(rows,objects,keys,blocks,value):
    # For labelled vector interval plots only. Do not assume object order.
    strokes=[o['rect'] for o in objects if o['type']=='s']
    dots=[o['rect'] for o in objects if 'f' in o['type'] and all(x[0]=='c' for x in o['items'])]
    zero=one((k for k in keys if value(k)=='0'),'identify zero label')
    l,_,r,_=blocks[zero]['bbox']
    axis=one((v for v in strokes if v.width<.5 and l-2<=v.x0<=r+2 and v.height>20),'locate zero axis')
    pairs=[];scales=[]
    for row in rows:
        key=one((k for k in keys if value(k)==row['group']+' '+row['estimate']),'resolve figure row')
        _,y,_,h=blocks[key]['bbox']
        dot=one((v for v in dots if y<=(v.y0+v.y1)/2<=h),'resolve plotted point')
        center=(dot.x0+dot.x1)/2;cy=(dot.y0+dot.y1)/2
        bar=one((v for v in strokes if v.height<.5 and v.width>1 and abs(v.y0-cy)<1),'resolve interval')
        if float(row['estimate']):scales.append((center-axis.x0)/float(row['estimate']))
        pairs.append(dict(group=row['group'],marker=center,interval=[bar.x0,bar.x1]))
    require(scales and min(scales)>0,'point direction vs zero')
    scale=sum(scales)/len(scales)
    for item,row in zip(pairs,rows):
        for x,field in zip([item['marker']]+item['interval'],['estimate','low','high']):
            require(abs(axis.x0+scale*float(row[field])-x)<1.6,'vector point or interval vs table')
    return dict(axis=axis.x0,relative_scale=scale,rows=pairs)
