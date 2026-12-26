"""Read selected PDF geometry. Keep marks, links, words and decimal spellings intact."""
from decimal import Decimal
from hashlib import sha256
import re,unicodedata
import fitz

def require(ok,reason):
    if not ok: raise ValueError(reason)

def clean(v):
    return ' '.join(unicodedata.normalize('NFKC',str(v)).replace('−','-').split())

def norm(v):return clean(v).casefold().replace(' ','')
def numbers(txt):
    return re.findall(r'(?<![\w.])[-+]?\d+(?:\.\d+)?(?!\d|\.\d)',clean(txt))

def bounds(doc,cfg,field):
    n=cfg['page']
    require(type(n)==int and 1<=n<=len(doc),'physical page out of bounds')
    page=doc[n-1];box=fitz.Rect(cfg[field])
    require(not page.rotation and box in page.rect and not box.is_empty and box.width>10 and box.height>8,
            'select an in-page rectangle on unrotated source')
    return page,box

def caption(cfg,kind,anchors,box):
    tag=clean(cfg['label'])
    m=re.fullmatch(r'(Fig(?:ure)?\.?|Table|图|表)\s*(\d+)(.*)',tag,re.I)
    require(m and (m[1].lower() in ('table','表'))==(kind=='table'),'specify the printed '+kind+' number')
    pattern=(r'(?:Table|表)' if kind=='table' else r'(?:Fig(?:ure)?\.?|图)')+r'\s*'+m[2]+r'(?!\d)(?:[:.、：]|\s*\n)'
    hits=[]
    for key,b in anchors.items():
        if b['page']!=cfg['page']:continue
        for match in re.finditer(r'(?:^|\n)\s*'+pattern,b['text'],re.I):
            rect=fitz.Rect(b['bbox'])
            gap=max(0,rect.y0-box.y1,box.y0-rect.y1)
            if gap<=max(42,box.height*.30) and min(rect.x1,box.x1)>max(rect.x0,box.x0):
                hits.append((key,match.group(0).strip()))
    require(len(hits)==1,f'{tag} p.{cfg["page"]}: need a single adjacent caption in cited blocks, found {len(hits)}')
    return dict(page=cfg['page'],label=tag,block=hits[0][0],print_label=hits[0][1])

def picture(doc,cfg,anchors):
    p,b=bounds(doc,cfg,'clip')
    info=caption(cfg,'figure',anchors,b)
    pix=p.get_pixmap(clip=b,matrix=fitz.Matrix(3,3),alpha=False)
    blob=pix.tobytes('png')
    require(len(set(pix.samples[::41]))>=2,'empty image crop')
    info.update(clip=list(b),embedded_sha256=sha256(blob).hexdigest(),pixels=[pix.width,pix.height],
                review='Inspect the selected panel and its legibility against the original. Caption number checked, subpanel interpreted by reader.')
    return info,blob

def matrix(doc,cfg,anchors):
    p,b=bounds(doc,cfg,'area')
    refbox=b;heading=None
    if 'extent'in cfg or 'header_area'in cfg:
        # The displayed subset may be far from the printed caption. Require
        # a second, explicitly reviewed rectangle for the complete source.
        _,refbox=bounds(doc,cfg,'extent')
        _,heading=bounds(doc,cfg,'header_area')
        require(b in refbox and heading in refbox and heading.y1<=b.y0 and
                heading.x0<=cfg['cuts'][0] and heading.x1>=b.x1,'data and header must be separate inside one complete table')
        interior=clean(p.get_text(clip=refbox))
        require(not re.search(r'(?i)(?:table|fig(?:ure)?[.]?|图|表)\s*[0-9]+[:.：]',interior),
                'another caption in the selected table')
        # Do not bridge empty space or a free paragraph as if it were one table.
        bands=sorted(set(round((w[1]+w[3])/2)for w in p.get_text('words',clip=refbox)))
        require(bands and all(l-r<=max(24,heading.height) for r,l in zip(bands,bands[1:])),
                'gap inside extent, check table boundaries')
        require(not any(len(ln.split())>16 for ln in p.get_text(clip=refbox).splitlines()),'inspect intervening prose')
    ref=caption(cfg,'table',anchors,refbox)
    if heading is not None:
        require(any(v['page']==cfg['page'] and fitz.Rect(v['bbox']).intersects(heading) for v in anchors.values()),
                'cite table headers and source blocks')
        ref.update(extent=list(refbox),header_area=list(heading))
    cuts=[b.x0,*cfg['cuts'],b.x1]
    require(3<=len(cuts)<=6 and all(a<z for a,z in zip(cuts,cuts[1:])),'check increasing column boundaries')
    head=cfg['header'];labels=cfg['series']
    require(len(head)==len(cuts)-2 and all(str(x).strip() for x in head),'identify every printed measurement header')
    def mid(w):return (w[1]+w[3])/2
    words=p.get_text('words')
    lo,hi=(heading.y0,heading.y1)if heading is not None else (b.y0-46,b.y0)
    cols=[]
    for j,token in enumerate(head,1):
        region=[w for w in words if cuts[j]<(w[0]+w[2])/2<cuts[j+1] and lo<mid(w)<hi]
        text=' '.join(w[4] for w in sorted(region,key=lambda w:(round(mid(w)/4),w[0])))
        require(norm(token) in norm(text),f'{cfg["label"]} column {j}: expected {token}, found {text}')
        cols.append(dict(wanted=token,printed=text,words=region))
    groups=[]
    for w in sorted(words,key=mid):
        if not b.x0<(w[0]+w[2])/2<b.x1 or not b.y0<mid(w)<b.y1:continue
        require(w[0]>=b.x0-1 and w[2]<=b.x1+1 and w[1]>=b.y0-1 and w[3]<=b.y1+1,'cut printed word '+w[4])
        require(not any(w[0]<x<w[2]for x in cuts[1:-1]),'cut intersects '+w[4])
        if not groups or abs(mid(w)-mid(groups[-1][0]))>max(2.8,.33*(w[3]-w[1])):groups.append([])
        groups[-1].append(w)
    raw=[]
    for g in groups:
        cells=[[w for w in sorted(g,key=lambda a:a[0]) if x<=(w[0]+w[2])/2<y] for x,y in zip(cuts,cuts[1:])]
        require(cells[0] and all(len(c)==1 for c in cells[1:]),f'{cfg["label"]}: incomplete row, merged value or unreadable marker near y={mid(g[0]):.1f}')
        values=[clean(c[0][4]) for c in cells[1:]]
        require(all(re.fullmatch(r'[+-]?\d+(?:\.\d+)?',v) for v in values),'non-decimal cell, do not impute')
        raw.append(dict(key=clean(' '.join(w[4] for w in cells[0])),values=values,words=cells))
    require(len(raw)>=2,'show at least two rows')
    mark=cfg.get('mark')
    rows=[];origin=[]
    if mark:
        require(len(raw)%2==0 and len(labels)==2,'pair consecutive marked and unmarked rows')
        for i in range(0,len(raw),2):
            a,z=raw[i:i+2]
            require(mark not in a['key'] and z['key'].endswith(mark) and clean(z['key'][:-len(mark)])==a['key'],
                    'row identities or on/off mark do not match')
            for j,h in enumerate(head):
                key=a['key']
                if '/' in cfg['key'] and re.fullmatch(r'[0-9]+ [0-9]+',key):
                    key=key.replace(' ',' / ')
                rows.append([key,h,a['values'][j],z['values'][j]])
                origin.append([[i,j],[i+1,j]])
        header=[cfg['key'],'Condition',*labels]
    else:
        require(len(labels)==len(head),'column count mismatch')
        header=[cfg['key'],*labels]
        for i,r in enumerate(raw):
            rows.append([r['key'],*r['values']])
            origin.append([[i,j] for j in range(len(head))])
    require(len(rows)<=8 and len({tuple(r[:-len(labels)])for r in rows})==len(rows),'split long table or clarify repeated key')
    if len(labels)==1:
        require(len(rows)==2,'specify exactly two rows to compare one series')
        pairs=[(r[-1],s[-1])for r,s in [rows]]
    else:pairs=[tuple(r[-len(labels):][:2])for r in rows]
    if cfg.get('validate_drop') is True:
        require(len(labels)==3 and all(Decimal(r[-3])-Decimal(r[-2])==Decimal(r[-1])for r in rows),
                'printed difference disagrees with displayed precision; check rounding')
    shifts=[Decimal(z)-Decimal(a)for a,z in pairs]
    stats=dict(count=len(shifts),up=sum(x>0 for x in shifts),down=sum(x<0 for x in shifts),equal=sum(x==0 for x in shifts))
    trend=next((k for k in ('up','down','equal')if stats[k]==len(shifts)),'mixed')
    require(trend==cfg.get('check'),f'{cfg["label"]}: comparison is {trend}, not {cfg.get("check")}. Check order, estimand and scope.')
    for i,(a,z) in enumerate(pairs,1):stats.update({'a'+str(i):a,'b'+str(i):z})
    ref.update(area=list(b),edges=cuts,headers=cols,raw=raw,rows=[header]+rows,origin_zero_based=origin,
               measure=cfg['measure'],direction=trend,comparisons=pairs,deltas=list(map(str,shifts)),stats=stats,
               review='Only selected cells. Confirm wording, measure, units and column interpretation from the paper.')
    return ref

def bind(item,blocks,doc):
    claims=item['claims'];require(1<=len(claims)<=4 and all(len(c)==2 for c in claims),'give a few claim anchors')
    keys=list(dict.fromkeys([c[0] for c in claims]+item['refs']))
    anchors={k:blocks[k] for k in keys}
    require(not ('picture'in item and 'matrix'in item),'one exhibit per page')
    tab=fig=blob=None
    if 'picture'in item:fig,blob=picture(doc,item['picture'],anchors)
    if 'matrix'in item:tab=matrix(doc,item['matrix'],anchors)
    stats=tab['stats'] if tab else {}
    def text(v,source):
        require(isinstance(v,str) and v.strip(),'empty statement')
        raw=re.sub(r'\{(?:[ab]\d+|count|up|down|equal)\}','',v)
        def named(m):
            # A caption reference is a locator, not a measured value. Require the
            # printed label on the same physical page as the cited statement.
            tag=m.group(1);pages={s['page']for s in source}
            require(any(s['page']in pages and re.search(r'(?im)^\s*'+re.escape(tag)+r'(?=[:.、：]|\s*$)',s['text']) for s in anchors.values()),'unmatched source locator '+tag)
            return ''
        raw=re.sub(r'(?i)\b((?:Table|Figure)\s+[0-9]+)\b',named,raw)
        for digit in numbers(raw):
            require(any(digit in numbers(s['text'])for s in source),f'number {digit} missing in the specified source blocks')
        if tab:
            require(not re.search(r'(?<!\w)\d+\.\d+',raw),'use cell slots for spoken table values')
            # Bind a reported number of increases/decreases to the column order.
            # A change in the sentence must not silently reuse the opposite slot.
            for hit in re.finditer(r'\{(up|down|equal)\}',v):
                clause=re.split(r'[.!?。；;，,]',v[:hit.start()])[-1]
                following=re.split(r'[.!?。；;，,]',v[hit.end():],1)[0]
                words=clause if clause.strip() else following
                signs=set()
                if re.search(r'(?i)\b(?:increas(?:e[sd]?|ing)|raises?|rose|rise[sn]?|higher|grew|up)\b|上升|升高|增加',words):signs.add('up')
                if re.search(r'(?i)\b(?:decreas(?:e[sd]?|ing)|reduces?|fell|falls?|lower(?:ed|s)?|drops?|down)\b|下降|降低|减少',words):signs.add('down')
                if re.search(r'(?i)\b(?:unchanged|equal|ties?|tied|same)\b|不变|持平|相等',words):signs.add('equal')
                require(signs=={hit[1]} and not re.search(r"(?i)\b(?:no|never|not|without|non)\b|并未|未见|没有",words),
                        'review comparison count and direction against selected pairs: '+hit.group())
            polarity=re.search(r'(?i)\b(lowers?|decreases?|reduces?|raises?|increases?)\b.{0,45}?\b(?:all|every)\s*\{count\}',v)
            if polarity:
                role='up' if polarity[1].lower().startswith(('rais','inc')) else 'down'
                require(tab['direction']==role,'direction is not supported for all displayed pairs')
            for a,z in re.findall(r'\{a(\d+)\}.{0,35}?\{b(\d+)\}',v):
                require(a==z,'the comparison mixes observations')
            for verb,n in re.findall(r'(?i)(rises?|falls?|increases?|decreases?|drops?)\s+from\s+\{a(\d+)\}',v):
                change=Decimal(tab['deltas'][int(n)-1])
                require((change>0 if verb.lower().startswith(('r','i')) else change<0),'spoken direction disagrees with row '+n)
        require('{'not in raw and '}'not in raw,'unsupported substitution')
        return v.format_map(stats).strip()
    title=text(item['title'],anchors.values());notes=text(item['notes'],anchors.values())
    assertions=[dict(block=k,claim=text(v,[blocks[k]])) for k,v in claims]
    duration=item['sec'];scope=item['scope']
    require(isinstance(scope,str)and scope.strip()and type(duration)is int and duration>0,'provide a limitation and time')
    require(notes not in [a['claim']for a in assertions],'separate explanation from displayed text')
    return dict(claim=title,statements=assertions,notes=notes,seconds=duration,uncertainty=scope,anchors=anchors,
                sources=[f"p. {v['page']} · block {k}"for k,v in anchors.items()],table=tab,figure=fig),blob
