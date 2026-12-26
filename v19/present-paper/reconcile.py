"""Replay an operator-reviewed measurement protocol. Never infer a statistic from a label."""
import csv
import re
from fractions import Fraction
import contract

class Hold(ValueError):
    pass

def require(ok, code, message):
    if not ok:
        raise Hold(code + ': ' + message)

def direction(work, evidence):
    src = work['instruction']
    spec = work['table']
    col = re.escape(spec['column'])
    place = r'table\s+' + re.escape(str(spec['number'])) + r'\s+on\s+(?:(?:physical|pdf)\s+)?page\s+' + re.escape(str(spec['page']))
    # Only full, affirmative requests in a narrow syntax. A detached polarity word
    # does not grant permission. Keep the actual sentence for the reviewer.
    order = r'(?P<polarity>highest|largest|greatest|lowest|smallest|least)'
    count = r'(?:two|2)'
    tail = r'(?:,\s*(?:including|with)\s+(?:all\s+)?ties)?[.?!]?'
    patterns = [
        r'(?:in|using|from)\s+' + place + r',\s*(?:list|show|report|give|identify|select)\s+(?:the\s+)?' +
        count + r'\s+' + order + r'\s+(?:distinct\s+)?(?:(?:printed|displayed)\s+)?(?:levels|values|readings)\s+(?:of|in|for)\s+' + col + tail,
        r'which\s+' + count + r'\s+[\w-]+\s+rank\s+' + order + r'\s+(?:in|on|by)\s+' + col + r'\s+in\s+' + place + tail
    ]
    clauses = re.split(r'(?<=[.?!])\s+',src.strip())
    directional = []
    for sent in clauses:
        s = ' '.join(sent.split())
        if re.search(r'\b(?:highest|largest|greatest|lowest|smallest|least|ascending|descending|bottom|top)\b',s,re.I):
            directional.append(sent)
    evidence['direction'] = {'requested_field':work['order'],'column':spec['column'],'clauses':directional}
    require(len(directional)==1,'direction','Need a single unambiguous ranking instruction for '+spec['column']+'; see recorded clauses')
    quote = directional[0]
    matches = [m for p in patterns if (m:=re.fullmatch(p,' '.join(quote.split()),re.I))]
    require(len(matches)==1,'direction','Confirm page, table, column, count and polarity of '+repr(quote))
    word = matches[0]['polarity'].lower()
    inferred = 'highest' if word in ('highest','largest','greatest') else 'lowest'
    evidence['direction'].update(order=inferred,start=src.index(quote),end=src.index(quote)+len(quote))
    require(inferred==work['order'],'direction',f'{quote} says {inferred}, structured order is {work["order"]}. Confirm before release.')

def numeric(s, where):
    v = str(s).strip().replace('−','-')
    require(re.fullmatch(r'[+-]?\d{1,36}(?:\.\d{1,36})?',v),'source','Need an unambiguous decimal at '+where)
    return Fraction(v)

def display(x, digits):
    scale = 10**digits
    whole, rem = divmod(abs(x.numerator)*scale, x.denominator)
    whole += int(2*rem>=x.denominator)
    return ('-' if x<0 and whole else '')+str(whole//scale)+(('.'+str(whole%scale).zfill(digits)) if digits else '')

def summaries(group):
    ordered = sorted(group)
    n = len(ordered)
    return dict(mean=sum(ordered)/n,median=(ordered[(n-1)//2]+ordered[n//2])/2,
                max=ordered[-1],min=ordered[0])

def check(src,listed,w,table,blocks,review,proof):
    proof.update(status='hold',basis='Human-approved source mapping. Exact arithmetic; round once, then rank printed levels.',
                 page=table['page'],number=table['number'])
    direction(w,proof)
    require(isinstance(review,dict) and review.get('recompute') is True,'permission',
            'Confirm read-only recalculation and an explicit measurement protocol before using the archive.')
    require(review.get('authority') and review.get('manifest_sha256')==contract.digest(src/'case.json'),
            'permission','Reconfirm approval for this exact manifest')
    info=contract.parse(src/'material.json')
    fn=review['source']
    require(fn==info.get('data') and fn in listed and review['data_sha256']==listed[fn],
            'source','Approved detail file must match the manifest and materials record')
    m=review['method']
    proof.update(review=review,article=info['primary'],article_sha256=listed[info['primary']],references={})
    for role in ('source','scope','measure','statistics','precision'):
        keys=review['refs'][role]
        require(isinstance(keys,list) and keys and all(k in blocks and blocks[k]['text'].strip() for k in keys),
                'source','Review paper blocks for '+role)
        proof['references'][role]=[dict(block=k,page=blocks[k]['page'],quote=blocks[k]['text'].strip()) for k in keys]
    rows=table['rows']
    names=[row[0] for row in rows[1:]]
    require(rows[0]==review['headings'] and names==review['keys'] and len(names)==len(set(names)) and
            table['unit']==m['unit'],'source','Row order, headings or unit differ from reviewed table')
    digits=m['digits']
    require(type(digits) is int and 0<=digits<=12 and review['rounding']=='half_up_once','precision','Approve decimal places and final half-up rounding')
    ops=m['operators']
    require(len(ops)==len(rows[0])-1 and set(ops)<={'max','min','mean','median'},'source','Review each statistic in printed order')
    ratio=m['factor']=='percent_per_record'
    require((ratio and m['unit']=='%' and m['divisor']!=m['value']) or
            (m['factor']=='direct' and 'divisor' not in m),'denominator','Review the per-record ratio, divisor and output scale')
    fields={m['axis'],m['value']}
    if ratio:fields.add(m['divisor'])
    interval=m['group']=='interval'
    require(m['scope'] in ('all','window') and (interval or (m['group']=='label' and m['scope']=='all')),
            'scope','Unsupported selection or row grouping')
    if interval:
        edges=[None if q is None else numeric(q,'group boundaries') for q in m['bounds']]
        require(len(edges)==len(names)+1 and all(x is not None for x in edges[1:-1]) and
                all(x is None or y is None or x<y for x,y in zip(edges,edges[1:])),
                'scope','Need increasing, contiguous left-closed groups')
        if m['scope']=='window':
            require(None not in edges and 'series_step' in m,'scope','A bounded window needs explicit ordered coverage')
    require(type(m['records']) is int and len(m['sizes'])==len(names) and all(type(q) is int and q>0 for q in m['sizes']),
            'scope','Verify expected group sizes and total record count')
    grouped=[[] for _ in names]
    outside=[];seen=[]
    with (src/fn).open(encoding='utf-8-sig',newline='') as fh:
        reader=csv.reader(fh,strict=True)
        headers=next(reader,[])
        require(len(set(headers))==len(headers) and fields<=set(headers) and all(x and x==x.strip() for x in headers),'source','Ambiguous or missing CSV header')
        for line,cells in enumerate(reader,2):
            at=f'{fn} row {line}'
            require(len(cells)==len(headers) and line==reader.line_num,'source','Expected a single complete CSV row at '+at)
            r=dict(zip(headers,cells))
            axis=r[m['axis']]
            if interval:
                n=numeric(axis,at+' '+m['axis'])
                ix=[i for i,(a,b) in enumerate(zip(edges,edges[1:])) if (a is None or n>=a) and (b is None or n<b)]
                if not ix and m['scope']=='window':
                    outside.append(line)
                    continue
                seen.append(n)
            else:
                ix=[i for i,key in enumerate(names) if key==axis]
            require(len(ix)==1,'scope','Cannot assign '+at+' to exactly one reviewed group')
            value=numeric(r[m['value']],at+' '+m['value'])
            if ratio:
                d=numeric(r[m['divisor']],at+' '+m['divisor'])
                require(d>0,'denominator',at+' needs a positive '+m['divisor']+' for '+m['value'])
                value=100*value/d
            grouped[ix[0]].append((line,value))
    proof.update(included={name:[i for i,_ in group] for name,group in zip(names,grouped)},excluded=outside)
    sizes=[len(g) for g in grouped]
    require(sum(sizes)+len(outside)==m['records'] and sizes==m['sizes'],'scope',
            f'{fn} group counts {sizes}, expected {m["sizes"]} across {m["records"]} rows')
    if 'series_step' in m:
        step=numeric(m['series_step'],'series step')
        require(interval and step>0 and seen==[edges[0]+step*i for i in range(len(seen))] and
                edges[0]+len(seen)*step==edges[-1],'scope','Missing, duplicate or unordered window key')
    errors=[];cells=proof['cells']=[]
    for i,g in enumerate(grouped,1):
        stats=summaries([x for _,x in g])
        for j,op in enumerate(ops,1):
            literal=rows[i][j]
            here=f'PDF p.{table["page"]} table {table["number"]}, {names[i-1]}, {rows[0][j]}'
            found=re.fullmatch(r'([+−-]?\d+)(?:\.(\d+))?(?:\s*'+re.escape(m['unit'])+r')?',literal)
            require(found and len(found[2] or '')==digits,'precision',f'{here}: {literal!r} needs {digits} decimal places')
            raw=stats[op]
            target=display(raw,digits)
            v=found[1]+(('.'+found[2]) if found[2] else '')
            entry=dict(row=i,col=j,operator=op,raw=str(raw),expected=target,printed=literal,rect=table['rects'][i][j])
            cells.append(entry)
            if numeric(v,here)!=Fraction(target):
                errors.append(f'{here}: printed {literal}, recomputed {target} {m["unit"]} from {fn}')
    proof['mismatches']=errors
    require(not errors,'values',' | '.join(errors[:6]))
    c=rows[0].index(table['column'])
    bins={}
    for q in cells:
        if q['col']==c:bins.setdefault(Fraction(q['expected']),[]).append(q['row'])
    levels=sorted(bins,reverse=w['order']=='highest')[:w['places']]
    ties=[bins[x] for x in levels]
    proof['ranked_rows']=ties
    require(ties==[[r['row'] for r in x['rows']]for x in table['selection']['levels']],'ranking','Verify rounded ties and ranking direction')
    proof['status']='verified'
